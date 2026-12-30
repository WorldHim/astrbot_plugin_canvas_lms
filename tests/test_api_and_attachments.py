from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest
from canvasapi.exceptions import CanvasException, Forbidden, InvalidAccessToken
from fakes import TOKEN, FakeAPI, make_settings

from canvas_lms.api.service import (
    MAX_INFLIGHT_WORKERS,
    AssignmentBucket,
    CanvasAPI,
    CanvasClients,
    FileInfo,
    extract_announcement_files,
    extract_assignment_files,
)
from canvas_lms.attachments import build_file_link, collect_attachments
from canvas_lms.errors import (
    CanvasAuthError,
    CanvasError,
    CanvasNetworkError,
    CanvasTimeoutError,
)


class FakeCourse:
    def __init__(self) -> None:
        self.assignment_calls: list[tuple[tuple, dict]] = []
        self.todo = [SimpleNamespace(assignment={"id": 9, "course_id": 3})]

    def get_assignments(self, **kwargs):
        self.assignment_calls.append(((), kwargs))
        return [{"id": 1}]

    def get_assignment(self, assignment_id, **kwargs):
        self.assignment_calls.append(((assignment_id,), kwargs))
        return SimpleNamespace(id=assignment_id)

    def get_discussion_topics(self, **kwargs):
        return [{"id": 2, "is_announcement": True}]

    def get_discussion_topic(self, topic_id):
        if topic_id == 5:
            return SimpleNamespace(
                id=topic_id,
                is_announcement=False,
                attachments=[{"id": 77, "display_name": "private.pdf"}],
                message='<a href="/files/77">private link</a>',
            )
        return SimpleNamespace(id=topic_id, is_announcement=topic_id != 5, attachments=[])

    def get_folders(self):
        return [SimpleNamespace(id=1, name="Root", parent_folder_id=None)]

    def get_files(self):
        return [
            SimpleNamespace(id=10, display_name="a.txt", folder_id=1, size=3, locked_for_user=False)
        ]


class FakeStreamResponse:
    def __init__(self, chunks, status_code=200, headers=None) -> None:
        self.chunks = list(chunks)
        self.status_code = status_code
        self.headers = headers or {}
        self.read_chunks = 0
        self.closed = False

    def iter_content(self, chunk_size):
        for chunk in self.chunks:
            self.read_chunks += 1
            yield chunk

    def close(self):
        self.closed = True


class FakeClient:
    def __init__(self) -> None:
        self.course = FakeCourse()
        self.calls: list[object] = []
        self.file = SimpleNamespace(
            size=3, display_name="a.txt", get_contents=lambda binary=True: b"abc"
        )
        self.fail: Exception | None = None
        self.course_file = self.file
        self.file_url = "https://canvas.example.edu/files/10/download"
        self.stream_response = FakeStreamResponse([b"abc"])
        self.stream_calls: list[tuple[str, dict]] = []
        self.stream_error: Exception | None = None
        self.stream_delay = 0.0

    def _check(self) -> None:
        if self.fail is not None:
            raise self.fail

    def get_current_user(self):
        self._check()
        self.calls.append("current_user")
        return SimpleNamespace(id=8, name="Alice")

    def get_courses(self, **kwargs):
        self._check()
        self.calls.append(("courses", kwargs))
        return iter([{"id": 1}])

    def get_course(self, course_id, **kwargs):
        self._check()
        self.calls.append(("course", course_id, kwargs))
        return self.course

    def get_todo_items(self):
        return iter(self.course.todo)

    def get_file(self, file_id):
        self.calls.append(("file", file_id))
        return SimpleNamespace(
            size=self.file.size,
            display_name="a.txt",
            url=self.file_url,
        )

    def stream_get(self, url, **kwargs):
        self.stream_calls.append((url, kwargs))
        if self.stream_error is not None:
            raise self.stream_error
        if self.stream_delay:
            time.sleep(self.stream_delay)
        return self.stream_response


class FakeClients:
    def __init__(self, client) -> None:
        self.client = client
        self.seen = []

    def get(self, settings):
        self.seen.append(settings.token)
        return self.client


@pytest.mark.anyio
async def test_api_calls_use_expected_canvas_arguments():
    client = FakeClient()
    clients = FakeClients(client)
    api = CanvasAPI(clients)
    settings = make_settings()
    assert (await api.get_current_user(settings)).name == "Alice"
    assert list(await api.list_courses(settings)) == [{"id": 1}]
    assert ("courses", {"include": ["html_url"], "enrollment_state": "active"}) in client.calls
    assert list(await api.list_assignments(settings, 9, AssignmentBucket.FUTURE)) == [{"id": 1}]
    assert client.course.assignment_calls[-1] == (
        (),
        {"include": ["submission"], "bucket": "future"},
    )
    assert list(await api.list_assignments(settings, 9, AssignmentBucket.ALL)) == [{"id": 1}]
    assert client.course.assignment_calls[-1] == ((), {"include": ["submission"]})
    await api.get_assignment(settings, 9, 12)
    assert client.course.assignment_calls[-1] == (
        (12,),
        {"include": ["submission"], "all_dates": True},
    )
    assert len(list(await api.list_announcements(settings, 9))) == 1
    assert await api.get_announcement(settings, 9, 2) is not None
    assert await api.get_announcement(settings, 9, 5) is None
    assert len(await api.list_todo(settings)) == 1
    tree = await api.get_course_files(settings, 9)
    assert tree[0].name == "Root" and tree[0].children[0].name == "a.txt"

    client.calls.clear()
    course = client.course
    assert list(await api.list_assignments(settings, 9, course=course)) == [{"id": 1}]
    assert len(list(await api.list_announcements(settings, 9, course=course))) == 1
    await api.get_assignment(settings, 9, 12, course=course)
    assert await api.get_announcement(settings, 9, 2, course=course) is not None
    await api.get_course_files(settings, 9, course=course)
    await api.get_assignment_files(settings, 9, 12, course=course)
    await api.get_announcement_files(settings, 9, 2, course=course)
    assert client.calls == []
    assert await api.get_announcement_files(settings, 9, 5, course=course) == []


@pytest.mark.anyio
async def test_download_size_and_bytes_guards():
    settings = make_settings()
    client = FakeClient()
    api = CanvasAPI(FakeClients(client), stream_get=client.stream_get)
    file_obj, payload = await api.download_file_bytes(settings, 10)
    assert payload == b"abc" and file_obj.display_name == "a.txt"
    assert client.stream_calls[-1][0] == client.file_url
    assert client.stream_calls[-1][1]["headers"]["Authorization"] == f"Bearer {TOKEN}"
    assert client.stream_calls[-1][1]["stream"] is True

    before = len(client.stream_calls)
    client.file.size = 999
    _file, payload = await api.download_file_bytes(settings, 10, max_bytes=5)
    assert payload is None
    assert len(client.stream_calls) == before

    client.file.size = 1
    client.stream_response = FakeStreamResponse(["snow"])
    _file, payload = await api.download_file_bytes(settings, 10)
    assert payload == b"snow"

    response = FakeStreamResponse([b"123", b"456", b"789"])
    client.stream_response = response
    _file, payload = await api.download_file_bytes(settings, 10, max_bytes=5)
    assert payload is None
    assert response.closed is True and response.read_chunks == 2

    response = FakeStreamResponse([b"full"], headers={"Content-Length": "999"})
    client.stream_response = response
    _file, payload = await api.download_file_bytes(settings, 10, max_bytes=5)
    assert payload is None and response.read_chunks == 0 and response.closed is True

    response = FakeStreamResponse([object()])
    client.stream_response = response
    client.file.size = 1
    _file, payload = await api.download_file_bytes(settings, 10)
    assert payload is None
    assert response.closed is True

    client.file_url = "https://files.other.example/f/10"
    client.stream_response = FakeStreamResponse([b"x"])
    _file, payload = await api.download_file_bytes(settings, 10)
    assert payload == b"x"
    assert "Authorization" not in client.stream_calls[-1][1]["headers"]


@pytest.mark.anyio
async def test_download_timeout_and_worker_gate_are_bounded():
    settings = make_settings()
    client = FakeClient()
    client.stream_delay = 0.05
    api = CanvasAPI(FakeClients(client), stream_get=client.stream_get, download_timeouts=0.005)
    with pytest.raises(CanvasTimeoutError):
        await api.download_file_bytes(settings, 10)
    await asyncio.sleep(0.08)

    active = {"now": 0, "max": 0}

    def slow():
        active["now"] += 1
        active["max"] = max(active["max"], active["now"])
        try:
            time.sleep(0.3)
            return SimpleNamespace(id=8, name="Alice")
        finally:
            active["now"] -= 1

    client.get_current_user = slow
    worker_api = CanvasAPI(FakeClients(client))
    for _ in range(MAX_INFLIGHT_WORKERS):
        with pytest.raises(CanvasTimeoutError):
            await worker_api._call(settings, lambda _canvas: slow(), timeout=0.001)
    assert worker_api._active_workers == MAX_INFLIGHT_WORKERS
    with pytest.raises(CanvasTimeoutError):
        await worker_api.get_current_user(settings)
    assert active["max"] == MAX_INFLIGHT_WORKERS
    await asyncio.sleep(0.35)
    assert active["now"] == 0
    client.get_current_user = lambda: SimpleNamespace(id=8, name="Recovered")
    assert (await worker_api.get_current_user(settings)).name == "Recovered"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("raised", "expected", "key"),
    [
        (InvalidAccessToken("bad"), CanvasAuthError, "error.canvas.auth_invalid"),
        (Forbidden("no"), CanvasAuthError, "error.canvas.forbidden"),
        (CanvasException("boom"), CanvasError, "error.canvas.generic"),
        (OSError("offline"), CanvasNetworkError, "error.canvas.network"),
    ],
)
async def test_canvas_exceptions_become_localized_domain_errors(raised, expected, key):
    client = FakeClient()
    client.fail = raised
    api = CanvasAPI(FakeClients(client))
    with pytest.raises(expected) as error:
        await api.get_current_user(make_settings())
    assert error.value.key == key
    assert "tok-secret" not in error.value.localized("en-US")


@pytest.mark.anyio
async def test_slow_worker_times_out():
    client = FakeClient()
    client.get_current_user = lambda: time.sleep(0.05)
    api = CanvasAPI(FakeClients(client))
    with pytest.raises(CanvasTimeoutError):
        await api._call(make_settings(), lambda _canvas: client.get_current_user(), timeout=0.001)


def test_client_cache_is_partitioned_by_url_and_token_digest(monkeypatch):
    created: list[tuple[str, str]] = []

    def factory(url, token):
        created.append((url, token))
        return SimpleNamespace(url=url, token=token)

    monkeypatch.setattr("canvas_lms.api.service.Canvas", factory)
    clients = CanvasClients()
    first = make_settings()
    again = make_settings()
    other_token = make_settings(token="other")
    other_url = make_settings(base_url="https://other.example.edu")
    assert clients.get(first) is clients.get(again)
    assert clients.get(first) is not clients.get(other_token)
    assert clients.get(first) is not clients.get(other_url)
    assert len(created) == 3
    assert TOKEN not in clients._key(first)


def test_attachment_extraction_deduplicates_and_cleans_names():
    raw = SimpleNamespace(
        description=(
            'See <a href="/courses/1/files/22/download?download_fragment=yes&amp;x=1">'
            " Lecture &amp; notes </a> and "
            '<a href="https://canvas.example.edu/files/23">link</a> '
            '<a href="/files/22">duplicate</a>'
        ),
        attachments=[
            {"id": 21, "display_name": "slides.pdf", "url": "https://files/21", "size": 7},
            {"id": 21, "display_name": "slides.pdf", "url": "https://files/21"},
            {"id": "bad"},
            "ignored",
        ],
    )
    files = extract_assignment_files(raw)
    assert [item.file_id for item in files] == [21, 22, 23]
    assert files[0].size == 7
    assert files[1].name == "Lecture & notes"
    assert files[1].url == "/courses/1/files/22/download?download_fragment=yes&x=1"
    assert files[2].name == "file_23"
    assert (
        extract_announcement_files(SimpleNamespace(message=raw.description, attachments=[]))[
            0
        ].file_id
        == 22
    )
    assert extract_assignment_files(SimpleNamespace(description=None, attachments=None)) == []


@pytest.mark.anyio
async def test_attachment_downloads_sanitize_names_and_fall_back_on_failures(tmp_path):
    api = FakeAPI()
    api.assignment_files = [
        FileInfo(1, "../../evil name.txt", "", 2),
        FileInfo(2, "missing.pdf", "https://files/2", 3),
        FileInfo(3, "too-big.zip", "", 4),
    ]
    api.downloads = {1: b"ok", 2: CanvasError("error.canvas.generic"), 3: "TOO_BIG"}
    api.file_names[1] = "../../evil name.txt"
    settings = make_settings()
    outcome = await collect_attachments(
        api=api,
        settings=settings,
        course_id=101,
        kind="assignment",
        item_id=201,
        temp_dir=tmp_path,
    )
    assert len(outcome.files) == 1
    downloaded = outcome.files[0]
    assert downloaded.name == "_.._evil name.txt"
    assert downloaded.path.parent == tmp_path
    assert downloaded.path.read_bytes() == b"ok"
    assert TOKEN not in str(downloaded.path)
    assert [link.name for link in outcome.fallback] == ["missing.pdf", "too-big.zip"]
    assert outcome.fallback[0].url == "https://files/2"
    assert outcome.fallback[1].url == "https://canvas.example.edu/courses/101/files/3"
    assert outcome.notice is None
    assert (
        build_file_link("https://canvas.example.edu/", "101", api.assignment_files[0]).url
        == "https://canvas.example.edu/courses/101/files/1"
    )
    relative = FileInfo(4, "relative.pdf", "courses/101/files/4/download?verifier=x", 1)
    assert (
        build_file_link("https://canvas.example.edu/", "101", relative).url
        == "https://canvas.example.edu/courses/101/files/4/download?verifier=x"
    )
    unsafe = FileInfo(5, "bad.pdf", "javascript:alert(1)", 1)
    assert (
        build_file_link("https://canvas.example.edu", "101", unsafe).url
        == "https://canvas.example.edu/courses/101/files/5"
    )


@pytest.mark.anyio
async def test_attachment_empty_notice(tmp_path):
    outcome = await collect_attachments(
        api=FakeAPI(),
        settings=make_settings(language="en-US"),
        course_id=1,
        kind="announcement",
        item_id=2,
        temp_dir=tmp_path,
    )
    assert outcome.files == () and outcome.fallback == ()
    assert outcome.notice and "attachment" in outcome.notice.lower()
