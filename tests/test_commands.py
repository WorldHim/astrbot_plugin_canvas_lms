from __future__ import annotations

from types import SimpleNamespace

import pytest
from fakes import (
    FakeAPI,
    FakePoller,
    make_announcement,
    make_assignment,
    make_config,
    make_course,
    make_settings,
)

from canvas_lms.commands import (
    CanvasCommandService,
    CommandParseError,
    ParsedCommand,
    parse_argv,
    parse_attachment_data,
    parse_nav_data,
    render_help,
    tokenize_message,
)
from canvas_lms.core.file import build_file_tree
from canvas_lms.errors import CanvasAuthError, CanvasConfigError
from canvas_lms.i18n import translate
from canvas_lms.models import AttachmentOutcome, Response
from canvas_lms.poll.render import Event
from canvas_lms.poll.runner import PollResult, PollStatus


@pytest.fixture
def harness(tmp_path):
    api = FakeAPI()
    poller = FakePoller(PollResult(PollStatus.UNCHANGED))
    box = {"settings": make_settings(language="en-US"), "last_language": "en-US"}

    def settings_provider():
        value = box["settings"]
        if isinstance(value, Exception):
            raise value
        return value

    def language_provider():
        value = box["settings"]
        if isinstance(value, Exception):
            return box["last_language"]
        box["last_language"] = value.language
        return value.language

    service = CanvasCommandService(
        config=make_config(),
        settings_provider=settings_provider,
        language_provider=language_provider,
        api=api,
        poller=poller,
        temp_dir=tmp_path / "tmp",
    )
    return service, api, poller, box


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        ([], ParsedCommand("user", {})),
        (["help"], ParsedCommand("help", {})),
        (["--help"], ParsedCommand("help", {})),
        (["courses"], ParsedCommand("courses", {})),
        (["todo"], ParsedCommand("todo", {})),
        (["refresh"], ParsedCommand("refresh", {})),
        (["course", "12"], ParsedCommand("course", {"course_id": 12})),
        (["files", "012"], ParsedCommand("files", {"course_id": 12})),
        (["announcements", "1"], ParsedCommand("announcements", {"course_id": 1})),
        (["assignment", "1", "2"], ParsedCommand("assignment", {"course_id": 1, "item_id": 2})),
        (["announcement", "3", "4"], ParsedCommand("announcement", {"course_id": 3, "item_id": 4})),
        (["assignments", "7"], ParsedCommand("assignments", {"course_id": 7, "bucket": "all"})),
        (
            ["assignments", "7", "--bucket", "future"],
            ParsedCommand("assignments", {"course_id": 7, "bucket": "future"}),
        ),
        (
            ["assignments", "7", "--bucket=overdue"],
            ParsedCommand("assignments", {"course_id": 7, "bucket": "overdue"}),
        ),
        (
            ["attachments", "7", "assignment", "9"],
            ParsedCommand("attachments", {"course_id": 7, "kind": "assignment", "item_id": 9}),
        ),
        (
            ["attachments", "7", "announcement", "9"],
            ParsedCommand("attachments", {"course_id": 7, "kind": "announcement", "item_id": 9}),
        ),
    ],
)
def test_parse_valid_commands(argv, expected):
    assert parse_argv(argv) == expected


@pytest.mark.parametrize(
    ("argv", "key"),
    [
        (["subscribe"], "cmd.error.unknown_subcommand"),
        (["unsubscribe"], "cmd.error.unknown_subcommand"),
        (["re-subscribe"], "cmd.error.unknown_subcommand"),
        (["courses", "extra"], "cmd.error.invalid_usage"),
        (["help", "extra"], "cmd.error.invalid_usage"),
        (["course"], "cmd.error.invalid_usage"),
        (["course", "0"], "cmd.error.invalid_integer"),
        (["course", "-1"], "cmd.error.invalid_integer"),
        (["course", "+1"], "cmd.error.invalid_integer"),
        (["course", "1.5"], "cmd.error.invalid_integer"),
        (["course", "abc"], "cmd.error.invalid_integer"),
        (["assignment", "1"], "cmd.error.invalid_usage"),
        (["assignment", "1", "2", "3"], "cmd.error.invalid_usage"),
        (["assignments"], "cmd.error.invalid_usage"),
        (["assignments", "1", "2"], "cmd.error.invalid_usage"),
        (["assignments", "1", "--unknown"], "cmd.error.invalid_usage"),
        (["assignments", "1", "--bucket"], "cmd.error.invalid_bucket"),
        (["assignments", "1", "--bucket=later"], "cmd.error.invalid_bucket"),
        (["assignments", "1", "--bucket", "FUTURE"], None),
        (["attachments", "1", "file", "3"], "cmd.error.invalid_attachment_kind"),
        (["attachments", "1", "assignment"], "cmd.error.invalid_usage"),
        (["attachments", "1", "assignment", "0"], "cmd.error.invalid_integer"),
    ],
)
def test_parse_invalid_commands(argv, key):
    if key is None:
        assert parse_argv(argv).args["bucket"] == "future"
    else:
        with pytest.raises(CommandParseError) as error:
            parse_argv(argv)
        assert error.value.key == key


def test_message_tokenization_and_callback_validation():
    assert tokenize_message("canvas") == []
    assert tokenize_message('canvas assignments 1 --bucket="future"') == [
        "assignments",
        "1",
        "--bucket=future",
    ]
    assert tokenize_message("courses") == ["courses"]
    with pytest.raises(CommandParseError) as error:
        tokenize_message('canvas "unterminated')
    assert error.value.key == "cmd.error.quotes"

    assert parse_nav_data({"argv": ["course", "1"]}) == ParsedCommand("course", {"course_id": 1})
    assert parse_nav_data({"argv": ["attach"]}) is None
    for invalid in (
        None,
        [],
        {"argv": "courses"},
        {"argv": []},
        {"argv": [1]},
        {"argv": ["refresh"]},
        {"argv": ["help"]},
        {"argv": ["attachments", "1", "assignment", "2"]},
        {"argv": ["course", "nan"]},
    ):
        assert parse_nav_data(invalid) is None
    assert parse_attachment_data({"type": "assignment", "course_id": 1, "item_id": 2}) == (
        1,
        "assignment",
        2,
    )
    assert parse_attachment_data({"type": "announcement", "course_id": "1", "item_id": "2"}) == (
        1,
        "announcement",
        2,
    )
    for invalid in (
        {},
        {"type": "file", "course_id": 1, "item_id": 2},
        {"type": "assignment", "course_id": 0, "item_id": 2},
        {"type": "assignment", "course_id": 1, "item_id": "x"},
    ):
        assert parse_attachment_data(invalid) is None


def test_help_is_bilingual_and_has_no_removed_subscription_commands():
    for language in ("zh-CN", "en-US"):
        text = render_help(language)
        assert "🧭" in text
        for name in (
            "courses",
            "assignments",
            "assignment",
            "announcements",
            "todo",
            "files",
            "attachments",
            "refresh",
        ):
            assert f"/canvas {name}" in text
        assert "/canvas subscribe" not in text.lower()
        assert "/canvas unsubscribe" not in text.lower()
    zh, en = render_help("zh-CN"), render_help("en-US")
    assert zh != en and "Canvas LMS" in zh and "Canvas LMS" in en


@pytest.mark.anyio
async def test_quoted_error_and_config_error_are_localized(harness):
    service, _api, _poller, box = harness
    error = await service.run_text('canvas "unterminated')
    assert isinstance(error, Response) and "quotes" in error.text.lower()
    box["settings"] = CanvasConfigError("error.config.token_required")
    failure = await service.run(["courses"])
    assert "canvas_access_token" in failure.text and "tok-secret" not in failure.text
    box["settings"] = make_settings(language="zh-CN")
    zh_error = await service.run_text('canvas "unterminated')
    assert zh_error.text != error.text and "引号" in zh_error.text
    box["settings"] = CanvasConfigError("error.config.token_required")
    zh_missing = await service.run(["courses"])
    assert "canvas_access_token" in zh_missing.text and zh_missing.text != failure.text


@pytest.mark.anyio
async def test_user_unknown_and_help_do_not_touch_canvas(harness):
    service, api, _poller, _box = harness
    api.error = CanvasAuthError("error.canvas.auth_invalid")
    for argv in ([], ["help"], ["bogus"]):
        response = await service.run(argv)
        assert isinstance(response, Response)
    assert (await service.run([])).text.count("Alice") == 0
    api.error = None
    user = await service.run([])
    assert "Alice" in user.text and "42" in user.text
    assert [spec.data["argv"] for spec in user.action_rows[0]] == [["courses"], ["todo"]]
    unknown = await service.run(["subscribe"])
    assert "subscribe" in unknown.text and "usage" in unknown.text.lower()


@pytest.mark.anyio
async def test_courses_list_cap_and_detail_keyboard(harness):
    service, api, _poller, _box = harness
    api.courses = [make_course(id=i, name=f"Course {i}", course_code=f"C{i}") for i in range(1, 24)]
    listed = await service.run(["courses"])
    assert "Course 1" in listed.text and "Course 20" in listed.text
    assert "Course 21" not in listed.text and "Course 23" not in listed.text
    assert translate("en-US", "list.truncated", remaining=3, total=23) in listed.text
    assert listed.action_rows[-1][0].data["argv"] == ["user"]
    detail_buttons = [spec for row in listed.action_rows[:-1] for spec in row]
    assert len(detail_buttons) == 20
    assert detail_buttons[0].data["argv"] == ["course", "1"]
    assert detail_buttons[-1].data["argv"] == ["course", "20"]
    assert all(len(row) <= 5 for row in listed.action_rows)

    api.course = make_course()
    detail = await service.run(["course", "101"])
    assert "Algorithms" in detail.text and "Fall 2026" in detail.text
    assert [spec.data["argv"] for spec in detail.action_rows[0]] == [
        ["assignments", "101"],
        ["announcements", "101"],
        ["files", "101"],
        ["courses"],
    ]
    api.courses = []
    empty = await service.run(["courses"])
    assert empty.action_rows == () and "no courses" in empty.text.lower()


@pytest.mark.anyio
async def test_assignment_list_buckets_detail_body_and_buttons(harness):
    service, api, _poller, _box = harness
    api.assignments = [make_assignment(id=i, name=f"Task {i}") for i in range(1, 24)]
    listed = await service.run(["assignments", "101", "--bucket=future"])
    assert "Task 1" in listed.text and "Task 20" in listed.text
    assert "Task 21" not in listed.text and "Task 23" not in listed.text
    assert translate("en-US", "list.truncated", remaining=3, total=23) in listed.text
    assert api.last_bucket.value == "future"
    buttons = [spec for row in listed.action_rows[:-1] for spec in row]
    assert len(buttons) == 20 and buttons[0].data["argv"] == ["assignment", "101", "1"]
    assert listed.action_rows[-1][0].data["argv"] == ["course", "101"]
    api.assignments = []
    empty = await service.run(["assignments", "101"])
    assert empty.action_rows == () and "no assignments" in empty.text.lower()

    api.assignment = make_assignment(
        attachments=[{"id": 9, "display_name": "worksheet.pdf", "url": "https://files/9"}],
        description='<p onclick="bad()">Read this.</p><script>alert(1)</script>',
    )
    detail = await service.run(["assignment", "101", "201"])
    assert "Homework 1" in detail.text and "worksheet.pdf" not in detail.text
    assert detail.body is not None and "Read this." in detail.body.html
    assert "script" not in detail.body.html and "onclick" not in detail.body.html
    assert detail.body.base_url == "https://canvas.example.edu/courses/101/assignments/201"
    assert [spec.action for spec in detail.action_rows[0]] == ["nav", "nav", "attachments"]
    attachment = detail.action_rows[0][2]
    assert attachment.data == {"type": "assignment", "course_id": 101, "item_id": 201}
    assert "worksheets" not in attachment.label or "worksheet" in attachment.label.lower()
    assert "/canvas attachments 101 assignment 201" in detail.text

    api.assignment = make_assignment(description="<script>only()</script>", attachments=[])
    plain = await service.run(["assignment", "101", "201"])
    assert plain.body is None
    assert [spec.action for spec in plain.action_rows[0]] == ["nav", "nav"]


@pytest.mark.anyio
async def test_announcement_list_detail_not_found_and_body(harness):
    service, api, _poller, _box = harness
    api.announcements = [make_announcement(id=i, title=f"News {i}") for i in range(1, 23)]
    listed = await service.run(["announcements", "101"])
    assert "News 1" in listed.text and "News 20" in listed.text and "🔔" in listed.text
    assert "News 21" not in listed.text and "News 22" not in listed.text
    assert translate("en-US", "list.truncated", remaining=2, total=22) in listed.text
    buttons = [spec for row in listed.action_rows[:-1] for spec in row]
    assert len(buttons) == 20 and buttons[-1].data["argv"] == ["announcement", "101", "20"]
    assert listed.action_rows[-1][0].data["argv"] == ["course", "101"]
    api.announcements = []
    assert "no announcements" in (await service.run(["announcements", "101"])).text.lower()

    api.announcement = make_announcement(
        attachments=[{"id": 8, "display_name": "slides.pdf"}],
        message="<p>Welcome!</p><iframe src='x'></iframe>",
        read_state="read",
    )
    detail = await service.run(["announcement", "101", "301"])
    assert "Welcome" in detail.text and "🔔" not in detail.text
    assert (
        detail.body is not None
        and "Welcome!" in detail.body.html
        and "iframe" not in detail.body.html
    )
    assert [spec.action for spec in detail.action_rows[0]] == ["nav", "nav", "attachments"]
    assert detail.action_rows[0][2].data["type"] == "announcement"
    api.announcement = None
    missing = await service.run(["announcement", "101", "404"])
    assert "not found" in missing.text.lower() and missing.action_rows == ()


@pytest.mark.anyio
async def test_todo_skips_malformed_entries_and_keys_buttons(harness):
    service, api, _poller, _box = harness
    api.todo = [
        SimpleNamespace(
            assignment={
                "id": 11,
                "course_id": 101,
                "name": "Todo A",
                "due_at": "2026-12-26T00:00:00Z",
                "html_url": "https://x/11",
                "submission": {"workflow_state": "unsubmitted"},
            },
            type="submitting",
        ),
        SimpleNamespace(assignment={"id": 12, "name": "No course"}),
        SimpleNamespace(assignment="not-a-dict"),
        SimpleNamespace(),
    ]
    todo = await service.run(["todo"])
    assert "Todo A" in todo.text and "No course" in todo.text
    buttons = [spec for row in todo.action_rows[:-1] for spec in row]
    assert len(buttons) == 1 and buttons[0].data["argv"] == ["assignment", "101", "11"]
    assert todo.action_rows[-1][0].data["argv"] == ["user"]

    api.todo = [
        SimpleNamespace(
            assignment={
                "id": 100 + index,
                "course_id": 101,
                "name": f"Todo {index}",
                "due_at": "2026-12-26T00:00:00Z",
                "html_url": f"https://x/{100 + index}",
                "submission": {"workflow_state": "unsubmitted"},
            },
            type="submitting",
        )
        for index in range(1, 26)
    ]
    long_todo = await service.run(["todo"])
    assert "Todo 1" in long_todo.text and "Todo 20" in long_todo.text
    assert "Todo 21" not in long_todo.text and "Todo 25" not in long_todo.text
    assert translate("en-US", "list.truncated", remaining=5, total=25) in long_todo.text
    long_buttons = [spec for row in long_todo.action_rows[:-1] for spec in row]
    assert len(long_buttons) == 20
    assert long_buttons[-1].data["argv"] == ["assignment", "101", "120"]
    api.todo = []
    empty = await service.run(["todo"])
    assert empty.action_rows == () and "nothing" in empty.text.lower()


@pytest.mark.anyio
async def test_files_renders_tree_or_empty_and_course_link(harness):
    service, api, _poller, _box = harness
    folders = [SimpleNamespace(id=1, name="Slides", parent_folder_id=None)]
    files = [
        SimpleNamespace(id=2, display_name="notes.pdf", folder_id=1, size=3, locked_for_user=False),
        SimpleNamespace(
            id=3, display_name="secret.zip", folder_id=None, size=3, locked_for_user=True
        ),
    ]
    api.files = build_file_tree(folders, files)
    response = await service.run(["files", "101"])
    assert "/courses/101/files" in response.text
    assert (
        "Slides" in response.text and "notes.pdf" in response.text and "secret.zip" in response.text
    )
    assert "🔒" in response.text
    assert response.action_rows[0][0].data["argv"] == ["course", "101"]
    api.files = []
    empty = await service.run(["files", "101"])
    assert "/courses/101/files" in empty.text and "📄" not in empty.text


@pytest.mark.anyio
async def test_canvas_errors_become_user_facing_warnings(harness):
    service, api, _poller, _box = harness
    api.error = CanvasAuthError("error.canvas.auth_invalid")
    for argv in (
        [],
        ["courses"],
        ["course", "1"],
        ["assignments", "1"],
        ["assignment", "1", "2"],
        ["announcements", "1"],
        ["announcement", "1", "2"],
        ["todo"],
        ["files", "1"],
    ):
        response = await service.run(argv)
        assert isinstance(response, Response)
        assert response.text.startswith("⚠️") and "token" in response.text.lower()


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("result", "needle"),
    [
        (PollResult(PollStatus.BUSY), "already running"),
        (PollResult(PollStatus.SKIPPED, reason="no_targets"), "No push chats"),
        (PollResult(PollStatus.INITIALIZED, courses={"1": {}, "2": {}}), "2 course"),
        (PollResult(PollStatus.UNCHANGED), "No Canvas changes"),
        (
            PollResult(
                PollStatus.NOTIFIED,
                events=(
                    Event("1", "2", "assignment", (None, {})),
                    Event("1", "3", "assignment", (None, {})),
                ),
            ),
            "2 update(s), 0 reminder(s)",
        ),
        (PollResult(PollStatus.FAILED, error="specific failure"), "specific failure"),
    ],
)
async def test_refresh_maps_every_poll_status(harness, result, needle):
    service, _api, poller, _box = harness
    poller.result = result
    response = await service.run(["refresh"])
    assert needle in response.text
    assert poller.calls == [True]
    assert response.action_rows == ()


@pytest.mark.anyio
async def test_attachments_command_returns_downloads_or_friendly_listing_error(harness, tmp_path):
    service, api, _poller, _box = harness
    from canvas_lms.api.service import FileInfo

    api.announcement_files = [FileInfo(7, "notes.txt", "https://files/7", 2)]
    api.downloads = {7: b"hello"}
    outcome = await service.run(["attachments", "101", "announcement", "301"])
    assert isinstance(outcome, AttachmentOutcome)
    assert len(outcome.files) == 1 and outcome.files[0].path.read_bytes() == b"hello"
    assert outcome.files[0].path.parent == tmp_path / "tmp"
    api.error = CanvasAuthError("error.canvas.auth_invalid")
    failed = await service.run(["attachments", "101", "announcement", "301"])
    assert isinstance(failed, Response) and "⚠️" in failed.text
    assert "token" in failed.text.lower()


@pytest.mark.anyio
async def test_navigation_service_rejects_non_navigation_commands(harness):
    service, api, _poller, box = harness
    api.course = make_course()
    response = await service.run_navigation(ParsedCommand("course", {"course_id": 101}))
    assert "Algorithms" in response.text
    for parsed in (
        ParsedCommand("refresh", {}),
        ParsedCommand("attachments", {"course_id": 1, "kind": "assignment", "item_id": 2}),
        ParsedCommand("help", {}),
    ):
        with pytest.raises(ValueError):
            await service.run_navigation(parsed)
    box["settings"] = CanvasConfigError("error.config.token_required")
    error = await service.run_navigation(ParsedCommand("course", {"course_id": 101}))
    assert "canvas_access_token" in error.text


@pytest.mark.anyio
async def test_language_switch_changes_help_commands_and_refresh(harness):
    service, _api, poller, box = harness
    english = await service.run(["help"])
    box["settings"] = make_settings(language="zh-CN")
    chinese = await service.run(["help"])
    assert english.text != chinese.text and "指令" in chinese.text
    poller.result = PollResult(PollStatus.UNCHANGED)
    assert (await service.run(["refresh"])).text == translate("zh-CN", "refresh.unchanged")
