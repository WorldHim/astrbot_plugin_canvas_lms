from __future__ import annotations

import asyncio
import base64
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fakes import (
    TZ,
    make_announcement,
    make_assignment,
    make_course,
)

from canvas_lms.core.file import build_file_tree, sanitize_filename
from canvas_lms.core.time import (
    format_datetime,
    format_remaining_time,
    parse_datetime,
    remaining_time,
)
from canvas_lms.renderers.announcement import (
    render_announcement_detail,
    render_announcement_list_item,
)
from canvas_lms.renderers.assignment import (
    render_assignment_detail,
    render_assignment_list_item,
)
from canvas_lms.renderers.body import (
    MAX_HTML_CHARS,
    inline_canvas_images,
    prepare_body_html,
)
from canvas_lms.renderers.course import render_course_detail, render_course_list_item
from canvas_lms.renderers.file import render_file_tree
from canvas_lms.storage import StateStore, default_state


def test_parse_and_format_time_in_both_languages():
    parsed = parse_datetime("2026-12-26T00:00:00Z")
    assert parsed == datetime(2026, 12, 26, tzinfo=UTC)
    assert format_datetime(parsed, TZ, "zh-CN") == "2026-12-26 08:00"
    assert parse_datetime("2026-12-25T16:00:00+08:00") == datetime(2026, 12, 25, 8, 0, tzinfo=UTC)
    assert parse_datetime("2026-12-25T08:00:00").tzinfo is UTC
    assert parse_datetime(None) is None
    assert parse_datetime("not-a-date") is None
    assert format_datetime(None, TZ, "en-US") == "Unknown"


@pytest.mark.parametrize(
    ("delta", "kind", "zh", "en"),
    [
        (None, "none", "无截止时间", "no due date"),
        (timedelta(seconds=-1), "expired", "已截止", "Past deadline"),
        (timedelta(minutes=59), "minutes", "59分钟", "59m"),
        (timedelta(hours=2, minutes=5), "hours", "2小时5分钟", "2h 5m"),
        (timedelta(days=3, hours=4), "days", "3天4小时", "3d 4h"),
    ],
)
def test_remaining_time(delta, kind, zh, en):
    now = datetime(2026, 12, 25, tzinfo=UTC)
    date = None if delta is None else now + delta
    assert remaining_time(date, now).kind == kind
    assert format_remaining_time(date, "zh-CN", now) == zh
    assert format_remaining_time(date, "en-US", now) == en


def test_course_renderers_include_identity_term_teachers_and_url():
    course = make_course()
    listed = render_course_list_item(course, 1, "en-US")
    assert "1. [ID 101] CS101 Algorithms" in listed
    detail = render_course_detail(course, "en-US")
    for expected in ("Algorithms", "101", "CS101", "Fall 2026", "Ada, Grace", "/courses/101"):
        assert expected in detail
    sparse = render_course_detail(SimpleNamespace(id=5, name=""), "en-US")
    assert "Unknown" in sparse and "Not provided" in sparse


def test_assignment_renderers_cover_grading_submission_and_due():
    graded = make_assignment(
        submission={"workflow_state": "graded", "grade": "9.5", "submitted_at": None}
    )
    text = render_assignment_detail(graded, TZ, "en-US")
    assert "Assignment ID: 201" in text
    assert "Score 9.5/10.00" in text
    assert "2026-12-26 08:00" not in text  # graded status supersedes due date
    points_grading = make_assignment(
        grading_type="letter_grade",
        points_possible=100,
        submission={"workflow_state": "graded", "grade": "A"},
    )
    assert "Score A" in render_assignment_detail(points_grading, TZ, "en-US")
    submitted = make_assignment(
        submission={
            "workflow_state": "submitted",
            "submitted_at": "2026-12-25T01:02:00Z",
            "grade": None,
        }
    )
    assert "submitted 2026-12-25 09:02" in render_assignment_detail(submitted, TZ, "en-US")
    pending = make_assignment(
        due_at="2026-12-26T00:00:00Z",
        submission={"workflow_state": "pending_review"},
    )
    assert "due 2026-12-26 08:00" in render_assignment_detail(pending, TZ, "en-US")
    undated = make_assignment(due_at=None, submission=None)
    assert "no due date" in render_assignment_detail(undated, TZ, "en-US")
    listed = render_assignment_list_item(undated, 3, TZ, "zh-CN")
    assert "[ID 201]" in listed and "/assignments/201" in listed


def test_announcement_read_state_is_a_bell_not_a_link():
    unread = make_announcement()
    assert "🔔" in render_announcement_list_item(unread, 1, "en-US")
    read = make_announcement(read_state="read")
    text = render_announcement_detail(read, "en-US")
    assert "🔔" not in text and "📢 Welcome" in text and "Announcement ID: 301" in text
    assert "/discussion_topics/301" in text


def test_file_tree_and_filename_sanitization():
    folders = [
        SimpleNamespace(id=1, name="Week 1", parent_folder_id=None),
        SimpleNamespace(id=2, name="Slides", parent_folder_id=1),
    ]
    files = [
        SimpleNamespace(
            id=3, display_name="notes.pdf", folder_id=2, size=100, locked_for_user=False
        ),
        SimpleNamespace(
            id=4, display_name="locked.zip", folder_id=None, size=10, locked_for_user=True
        ),
    ]
    rendered = render_file_tree(build_file_tree(folders, files), "en-US")
    lines = rendered.splitlines()
    assert lines[0].endswith("Week 1")
    assert "Slides" in lines[1] and lines[1].startswith("  -")
    assert "notes.pdf" in lines[2] and lines[2].startswith("    -")
    assert "locked.zip" in lines[3] and "🔒 (locked)" in lines[3]
    assert sanitize_filename(' a/b:c*?"<>|\n.txt ') == "a_b_c_______.txt"
    assert sanitize_filename("...") == "attachment"


@pytest.mark.anyio
async def test_state_store_round_trip_corruption_and_serialized_updates(tmp_path):
    store = StateStore(tmp_path / "nested" / "state.json")
    assert store.load() == default_state()

    async def increment(_state):
        count = store.load_count if hasattr(store, "load_count") else 0
        await asyncio.sleep(0)
        return count + 1

    # Each update's load happens under the per-store lock; the increment callback
    # runs synchronously between load and save, so 20 updates must all persist.
    def bump(state):
        state["files"]["count"] = int(state["files"].get("count", 0)) + 1

    await asyncio.gather(*(store.update(bump) for _ in range(20)))
    assert store.load()["files"]["count"] == 20
    assert not list((tmp_path / "nested").glob("*.tmp"))

    (store.path).write_text("{broken", encoding="utf-8")
    assert store.load() == default_state()


def test_state_nested_corruption_is_quarantined_and_rebuilt(tmp_path):
    payloads = [
        '{"schema_version": 1, "assignments": {"1": "broken"}}',
        '{"schema_version": 99, "assignments": {}}',
        '{"schema_version": 1, "courses": {"1": []}}',
        '{"schema_version": 1, "announcements": {"1": {"2": "broken"}}}',
        (
            '{"schema_version": 1, "assignments": '
            '{"1": {"2": {"if_reminded": "not-a-list"}}}}'
        ),
    ]
    for index, payload in enumerate(payloads):
        directory = tmp_path / f"corrupt-{index}"
        store = StateStore(directory / "state.json")
        store.path.parent.mkdir(parents=True, exist_ok=True)
        store.path.write_text(payload, encoding="utf-8")
        assert store.load() == default_state()
        backups = list(directory.glob("state.json.corrupt-*.bak"))
        assert len(backups) == 1
        assert backups[0].read_text(encoding="utf-8") == payload
        assert not store.path.exists()


def test_valid_legacy_state_is_upgraded_without_quarantine(tmp_path):
    store = StateStore(tmp_path / "legacy" / "state.json")
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text(
        '{"initialized": true, "courses": {}, "assignments": {}, "announcements": {}}',
        encoding="utf-8",
    )
    loaded = store.load()
    assert loaded["schema_version"] == 1 and loaded["initialized"] is True
    assert list((tmp_path / "legacy").glob("*.bak")) == []


def test_prepare_body_removes_active_content_and_empty_bodies():
    raw = (
        '<p style="color:red" onclick="x()">Hello <strong>world</strong></p>'
        '<script>alert(1)</script><style>p{}</style><iframe src="x"></iframe>'
    )
    cleaned = prepare_body_html(raw)
    assert "Hello" in cleaned and "world" in cleaned
    assert "script" not in cleaned.lower() and "onclick" not in cleaned
    assert "style=" not in cleaned and "iframe" not in cleaned.lower()
    assert prepare_body_html("<script>only()</script>") == ""
    assert prepare_body_html("   ") == ""
    assert prepare_body_html(None) == ""
    assert prepare_body_html("<p>" + "x" * (MAX_HTML_CHARS + 500) + "</p>")
    assert (
        len(prepare_body_html("<p>" + "x" * (MAX_HTML_CHARS + 500) + "</p>")) <= MAX_HTML_CHARS + 10
    )


def test_prepare_body_allowlist_blocks_active_markup_and_dangerous_urls():
    raw = (
        "<h2>Heading</h2><p>Hello <strong>world</strong>"
        "<script>alert(1)</script><style>body{display:none}</style>"
        "<iframe src='https://evil.example'>iframe fallback</iframe>"
        "<svg><script>alert(2)</script><circle/></svg>"
        "<form action='https://evil.example'><textarea>hidden</textarea></form>"
        "<meta http-equiv='refresh' content='0;url=https://evil.example'>"
        "<base href='https://evil.example'><link rel='stylesheet' href='x'>"
        "</p>"
        "<a href='javascript:alert(3)' onclick='x()'>link text</a>"
        "<a href='https://canvas.example.edu/courses/1'>Canvas</a>"
        "<img src='/courses/1/files/7/preview' onerror='alert(4)' srcset='https://evil.example/x' "
        "style='background:url(https://evil.example)'>"
        "<img src='/courses/1/files/8' src='https://evil.example/duplicate'>"
        "<table><tr><td colspan='2'>cell</td></tr></table>"
        "<details open><summary>More</summary>Body</details>"
    )
    cleaned = prepare_body_html(raw)
    assert "Heading" in cleaned and "<strong>world</strong>" in cleaned
    assert "link text" in cleaned and "Canvas" in cleaned
    assert "cell" in cleaned and "<details open>" in cleaned
    for forbidden in (
        "alert(",
        "display:none",
        "iframe fallback",
        "hidden",
        "evil.example",
        "onerror",
        "srcset",
        "javascript:",
        "http-equiv",
        "<script",
        "<style",
        "<iframe",
        "<svg",
        "<form",
        "<textarea",
        "<meta",
        "<base",
        "<link",
    ):
        assert forbidden not in cleaned
    assert cleaned.count("<img ") == 2
    assert "files/8" in cleaned and "duplicate" not in cleaned


def test_prepare_body_truncates_without_breaking_tags_or_losing_prefix():
    text = "word " * 10000
    cleaned = prepare_body_html(f"<p>{text}</p>")
    assert len(cleaned) <= MAX_HTML_CHARS
    assert cleaned.startswith("<p>word word ")
    assert "…" in cleaned or len(cleaned) == MAX_HTML_CHARS
    assert cleaned.count("<script") == 0
    # Malformed or unclosed active blocks never leak their payload.
    assert prepare_body_html("<p>ok</p><script><b>never closed") == "<p>ok</p>"
    assert prepare_body_html("<textarea><p>never</p></textarea>safe") == "safe"


@pytest.mark.anyio
async def test_inline_images_same_origin_only_and_deduplicated():
    calls: list[int] = []

    async def fetch(file_id: int, limit: int):
        calls.append(file_id)
        assert limit <= 10 * 1024 * 1024
        return b"\x89PNG\r\n\x1a\nfake"

    html = (
        '<p><img alt="a" src="/courses/1/files/7/preview"></p>'
        '<img src="https://evil.example/files/8/preview">'
        '<img src="data:image/png;base64,AAAA">'
        '<img src="/courses/1/files/7/preview">'
    )
    result = await inline_canvas_images(
        html,
        canvas_base_url="https://canvas.example.edu/",
        base_url="https://canvas.example.edu/courses/1/assignments/1",
        fetch_file=fetch,
    )
    assert calls == [7]
    encoded = base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode("ascii")
    assert result.count(f"data:image/png;base64,{encoded}") == 2
    assert "data:image/png;base64,AAAA" in result
    assert "evil.example" not in result
    assert "files/8" not in result

    unsafe_data = await inline_canvas_images(
        '<img src="data:image/svg+xml;base64,PHN2Zz4=">',
        canvas_base_url="https://canvas.example.edu/",
        base_url="https://canvas.example.edu/courses/1",
        fetch_file=fetch,
    )
    assert "svg+xml" not in unsafe_data


@pytest.mark.anyio
async def test_inline_images_keeps_cached_duplicates_after_twenty_unique_images():
    calls: list[int] = []
    failed_id = 99

    async def fetch(file_id: int, limit: int):
        calls.append(file_id)
        if file_id == failed_id:
            return None
        return b"\x89PNG\r\n\x1a\nfake"

    tags = [f'<img src="/courses/1/files/{failed_id}/preview">']
    tags.extend(f'<img src="/courses/1/files/{file_id}/preview">' for file_id in range(1, 21))
    tags.extend(
        [
            '<img src="/courses/1/files/7/preview">',
            f'<img src="/courses/1/files/{failed_id}/preview">',
            '<img src="/courses/1/files/21/preview">',
        ]
    )
    result = await inline_canvas_images(
        "".join(tags),
        canvas_base_url="https://canvas.example.edu/",
        base_url="https://canvas.example.edu/courses/1/assignments/1",
        fetch_file=fetch,
    )
    assert calls == [failed_id, *range(1, 21)]
    assert result.count("data:image/png;base64,") == 21
    assert "files/21" not in result and "files/99" not in result


@pytest.mark.anyio
async def test_inline_images_are_bounded_concurrent_and_respect_byte_budget(monkeypatch):
    active = {"now": 0, "max": 0}
    calls: list[int] = []

    async def fetch(file_id: int, limit: int):
        calls.append(file_id)
        active["now"] += 1
        active["max"] = max(active["max"], active["now"])
        try:
            await asyncio.sleep(0.005)
            return b"\x89PNG\r\n\x1a\nfake"
        finally:
            active["now"] -= 1

    tags = "".join(
        f'<img src="/courses/1/files/{file_id}/preview">' for file_id in range(1, 26)
    )
    result = await inline_canvas_images(
        tags,
        canvas_base_url="https://canvas.example.edu/",
        base_url="https://canvas.example.edu/courses/1",
        fetch_file=fetch,
    )
    assert active["max"] == 4 and active["now"] == 0
    assert calls == list(range(1, 21))
    assert result.count("data:image/png;base64,") == 20
    assert all(f"files/{file_id}" not in result for file_id in range(21, 26))

    monkeypatch.setattr("canvas_lms.renderers.body.MAX_TOTAL_INLINE_BYTES", 10)
    monkeypatch.setattr("canvas_lms.renderers.body.MAX_SOURCE_BYTES", 6)
    byte_calls: list[int] = []

    async def fetch_bytes(file_id: int, limit: int):
        byte_calls.append(file_id)
        return b"1234"

    byte_tags = "".join(
        f'<img src="/courses/1/files/{file_id}/preview">' for file_id in range(1, 5)
    )
    capped = await inline_canvas_images(
        byte_tags,
        canvas_base_url="https://canvas.example.edu/",
        base_url="https://canvas.example.edu/courses/1",
        fetch_file=fetch_bytes,
    )
    assert len(byte_calls) == 4
    assert capped.count("data:image/png;base64,") == 2


@pytest.mark.anyio
async def test_inline_images_total_timeout_drops_unfinished_images():
    async def slow(file_id: int, limit: int):
        await asyncio.sleep(0.05)
        return b"\x89PNG\r\n\x1a\nfake"

    tags = "".join(
        f'<img src="/courses/1/files/{file_id}/preview">' for file_id in range(1, 5)
    )
    result = await inline_canvas_images(
        tags,
        canvas_base_url="https://canvas.example.edu/",
        base_url="https://canvas.example.edu/courses/1",
        fetch_file=slow,
        time_budget=0.005,
    )
    assert "data:image" not in result
    await asyncio.sleep(0.06)
