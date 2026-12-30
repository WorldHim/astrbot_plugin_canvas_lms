from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

import pytest
from fakes import (
    TARGET,
    TZ,
    FakeAPI,
    RecordingSender,
    StaticResolver,
    make_announcement,
    make_assignment,
    make_config,
    make_course,
    make_settings,
)

from canvas_lms.core.records import FullRecord
from canvas_lms.errors import CanvasConfigError, CanvasTimeoutError
from canvas_lms.poll.diff import Event, diff
from canvas_lms.poll.fetch import fetch_snapshot
from canvas_lms.poll.reminder import collect_reminders
from canvas_lms.poll.render import build_notify_responses, build_reminder_responses
from canvas_lms.poll.runner import PollRunner, PollStatus
from canvas_lms.settings import load_settings
from canvas_lms.storage import StateStore

NOW = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)


def course_record() -> dict:
    return {
        "name": "Algorithms",
        "course_code": "CS101",
        "html_url": "https://canvas.example.edu/courses/1",
        "id": 1,
    }


def assignment_record(**overrides) -> dict:
    value = {
        "name": "Homework 1",
        "due_at": (NOW + timedelta(hours=5)).isoformat(),
        "html_url": "https://canvas.example.edu/courses/1/assignments/10",
        "submission": {"workflow_state": "unsubmitted", "submitted_at": None, "grade": None},
        "points_possible": 10,
        "grading_type": "points",
        "has_file": True,
        "if_reminded": [False, False, False, False, False],
    }
    value.update(overrides)
    return value


def full_record(assignments=None, announcements=None, courses=None) -> FullRecord:
    return FullRecord(
        courses=courses if courses is not None else {"1": course_record()},
        assignments=assignments if assignments is not None else {},
        announcements=announcements if announcements is not None else {},
    )


def test_diff_ignores_read_flags_but_detects_content_changes():
    old_assignment = assignment_record(if_reminded=[True, True, True, True, True])
    old = {
        "initialized": True,
        "courses": {"1": course_record()},
        "assignments": {"1": {"10": old_assignment}},
        "announcements": {
            "1": {
                "20": {
                    "title": "Welcome",
                    "read_state": "unread",
                    "html_url": "https://x/20",
                    "has_file": False,
                }
            }
        },
    }
    current = full_record(
        assignments={"1": {"10": assignment_record(if_reminded=[False] * 5)}},
        announcements={
            "1": {
                "20": {
                    "title": "Welcome",
                    "read_state": "read",
                    "html_url": "https://x/20",
                    "has_file": False,
                }
            }
        },
    )
    assert diff(old, current) == []

    changed = assignment_record(name="Homework 1 revised", has_file=False)
    events = diff(old, full_record(assignments={"1": {"10": changed}}))
    assert len(events) == 2
    assignment_event = next(event for event in events if event.type == "assignment")
    assert assignment_event.diff == (old_assignment, changed)
    assert assignment_event.is_created is False and assignment_event.is_removed is False
    # Removing the announcement is still a content change; only read_state is ignored.
    assert any(event.type == "announcement" and event.is_removed for event in events)


def test_diff_created_removed_and_orphans():
    base = full_record(assignments={"1": {"10": assignment_record()}})
    state = {"courses": base.courses, "assignments": base.assignments, "announcements": {}}
    no_course = full_record(courses={}, assignments=base.assignments)
    events = diff(state, no_course)
    assert [(event.type, event.is_removed) for event in events] == [("course", True)]
    assert all(event.course_id in no_course.courses or event.type == "course" for event in events)

    created = diff({"courses": base.courses, "assignments": {}, "announcements": {}}, base)
    assert len(created) == 1 and created[0].is_created and created[0].item_id == "10"


def test_diff_and_reminders_are_independent_of_mapping_insertion_order():
    courses_a = {
        "2": {**course_record(), "id": 2, "name": "Data"},
        "1": course_record(),
    }
    courses_b = {
        "1": course_record(),
        "2": {**course_record(), "id": 2, "name": "Data"},
    }
    assign_a = {
        "2": {
            "20": assignment_record(name="B"),
            "10": assignment_record(name="A"),
        },
        "1": {"30": assignment_record(name="C")},
    }
    assign_b = {
        "1": {"30": assignment_record(name="C")},
        "2": {
            "10": assignment_record(name="A"),
            "20": assignment_record(name="B"),
        },
    }
    current_a = full_record(assignments=assign_a, courses=courses_a)
    current_b = full_record(assignments=assign_b, courses=courses_b)
    empty = {"courses": {}, "assignments": {}, "announcements": {}}
    events_a = diff(empty, current_a)
    events_b = diff(empty, current_b)
    assert [(e.type, e.course_id, e.item_id) for e in events_a] == [
        ("course", "1", None),
        ("course", "2", None),
        ("assignment", "1", "30"),
        ("assignment", "2", "10"),
        ("assignment", "2", "20"),
    ]
    assert [(e.type, e.course_id, e.item_id) for e in events_b] == [
        (e.type, e.course_id, e.item_id) for e in events_a
    ]
    hours = [24, 12, 6, 3, 0]
    rem_a = collect_reminders(current_a, hours, 1, NOW)
    rem_b = collect_reminders(current_b, hours, 1, NOW)
    assert rem_a == rem_b == [("1", "30", 2), ("2", "10", 2), ("2", "20", 2)]


@pytest.mark.parametrize(
    ("remaining", "flags", "expected"),
    [
        (timedelta(hours=24, seconds=1), [False] * 5, None),
        (timedelta(hours=24), [False] * 5, 0),
        (timedelta(hours=13), [False] * 5, 0),
        (timedelta(hours=13), [True, False, False, False, False], None),
        (timedelta(hours=10), [True, False, False, False, False], 1),
        (timedelta(hours=12), [False] * 5, 1),
        (timedelta(hours=6), [False] * 5, 2),
        (timedelta(hours=3), [False] * 5, 3),
        (timedelta(hours=1), [False] * 5, 3),
        (timedelta(0), [False] * 5, 4),
        (timedelta(days=-89), [False] * 5, 4),
        (timedelta(days=-91), [False] * 5, None),
        (timedelta(hours=5), [True] * 5, None),
        (timedelta(hours=5), [False], 2),
        (timedelta(hours=5), [], 2),
    ],
)
def test_reminder_stage_boundaries_and_flags(remaining, flags, expected):
    record = assignment_record(due_at=(NOW + remaining).isoformat(), if_reminded=flags)
    current = full_record(assignments={"1": {"10": record}})
    assert collect_reminders(current, [24, 12, 6, 3, 0], 90, NOW) == (
        [("1", "10", expected)] if expected is not None else []
    )


def test_reminder_zero_grace_and_closed_deadline_and_grace_edges():
    def stage(remaining, hours=(24, 12, 6, 3, 0), grace=90):
        record = assignment_record(due_at=(NOW + remaining).isoformat())
        found = collect_reminders(
            full_record(assignments={"1": {"10": record}}),
            list(hours),
            grace,
            NOW,
        )
        return found[0][2] if found else None

    assert stage(timedelta(0), grace=0) == 4
    assert stage(timedelta(seconds=-1), grace=0) is None
    assert stage(timedelta(hours=1), grace=0) == 3
    assert stage(timedelta(days=-90), grace=90) == 4
    assert stage(timedelta(days=-90, seconds=-1), grace=90) is None
    assert stage(timedelta(0), hours=(24, 3), grace=0) == 1
    assert stage(timedelta(seconds=-1), hours=(24, 3), grace=0) is None
    assert stage(timedelta(seconds=1), hours=(24, 3), grace=0) == 1


@pytest.mark.parametrize(
    "submission",
    [
        {"workflow_state": "submitted"},
        {"workflow_state": "graded"},
        {"workflow_state": "pending_review"},
    ],
)
def test_reminders_skip_already_submitted(submission):
    record = assignment_record(submission=submission)
    assert (
        collect_reminders(
            full_record(assignments={"1": {"10": record}}), [24, 12, 6, 3, 0], 90, NOW
        )
        == []
    )


def test_reminders_include_unsubmitted_unknown_state_and_ignore_undated():
    current = full_record(
        assignments={
            "1": {
                "10": assignment_record(),
                "11": assignment_record(due_at=None),
                "12": assignment_record(submission={}),
                "13": assignment_record(submission={"workflow_state": "unsubmitted"}),
            }
        }
    )
    found = collect_reminders(current, [24, 12, 6, 3, 0], 90, NOW)
    assert {item[1] for item in found} == {"10", "12", "13"}


@pytest.mark.anyio
async def test_fetch_snapshot_normalizes_records_and_flags():
    api = FakeAPI()
    api.courses = [make_course()]
    api.assignments = [
        make_assignment(
            description='<a href="/courses/101/files/7">notes</a>',
            attachments=[{"id": 8, "display_name": "slides.pdf", "url": "https://files/8"}],
        ),
        make_assignment(id=202, name="Undated", due_at=None, submission=None),
    ]
    api.announcements = [
        make_announcement(),
        make_announcement(id=302, attachments=[{"id": 9, "display_name": "a.pdf"}]),
    ]
    snapshot = await fetch_snapshot(api, make_settings())
    assert snapshot.courses["101"]["name"] == "Algorithms"
    first = snapshot.assignments["101"]["201"]
    assert first["has_file"] is True
    assert first["if_reminded"] == [False] * 5
    assert first["submission"] == {
        "workflow_state": "unsubmitted",
        "submitted_at": None,
        "grade": None,
    }
    undated = snapshot.assignments["101"]["202"]
    assert undated["due_at"] is None and undated["if_reminded"] == [True] * 5
    assert snapshot.announcements["101"]["301"]["has_file"] is False
    assert snapshot.announcements["101"]["302"]["has_file"] is True
    assert "description" not in first


@pytest.mark.anyio
async def test_fetch_snapshot_reuses_courses_and_has_total_time_budget():
    api = FakeAPI()
    api.courses = [make_course(id=101), make_course(id=102), make_course(id=103)]
    api.assignments = [make_assignment(due_at=None, submission=None)]
    api.announcements = [make_announcement()]
    snapshot = await fetch_snapshot(api, make_settings())
    assert set(snapshot.courses) == {"101", "102", "103"}
    assert api.list_courses_calls == 1 and api.get_course_calls == 0
    assert api.list_assignments_calls == [101, 102, 103]
    assert api.list_announcements_calls == [101, 102, 103]

    api.delay = 0.05
    with pytest.raises(CanvasTimeoutError):
        await fetch_snapshot(api, make_settings(), time_budget=0.005)


def test_notify_responses_are_grouped_localized_batched_and_safe_for_removed():
    created = Event("1", "10", "assignment", (None, assignment_record()))
    removed = Event("1", "11", "announcement", ({"title": "Old"}, None))
    course_new = Event("1", None, "course", (None, course_record()))
    responses = build_notify_responses(
        {"1": course_record()}, [created, removed, course_new], TZ, "en-US"
    )
    assert len(responses) == 1
    text = responses[0].text
    for expected in (
        "📬 Canvas updates",
        "📚 Courses",
        "📝 Tasks",
        "📢 Posts",
        "🆕",
        "🗑️",
        "CS101 Algorithms",
    ):
        assert expected in text
    rows = responses[0].action_rows
    assert any(
        spec.action == "nav" and spec.data["argv"] == ["assignment", "1", "10"]
        for row in rows
        for spec in row
    )
    assert any(spec.action == "attachments" for row in rows for spec in row)
    assert not any("11" in str(spec.data) for row in rows for spec in row)
    many = [Event("1", str(i + 1), "announcement", (None, {"title": f"N{i}"})) for i in range(12)]
    batched = build_notify_responses({"1": course_record()}, many, TZ, "zh-CN")
    assert [len(item.action_rows) for item in batched] == [5, 5, 2]
    assert all(len(item.text) < 3000 for item in batched)


def test_reminder_responses_localized_and_complete():
    current = full_record(assignments={"1": {"10": assignment_record()}})
    reminders = [("1", "10", 2)]
    zh = build_reminder_responses(current, reminders, TZ, "zh-CN", NOW)
    en = build_reminder_responses(current, reminders, TZ, "en-US", NOW)
    assert len(zh) == len(en) == 1
    assert "⏰" in zh[0].text and "Homework 1" in zh[0].text and "小时" in zh[0].text
    assert (
        "⏰ Assignment reminders" in en[0].text
        and "Homework 1" in en[0].text
        and "5h" in en[0].text
    )
    attachment_row = en[0].action_rows[0]
    assert attachment_row[0].data["argv"] == ["assignment", "1", "10"]
    assert attachment_row[1].action == "attachments"
    assert build_reminder_responses(current, [("1", "missing", 0)], TZ, "en-US", NOW) == []


def make_runner(tmp_path, api, sender, *, settings=None, resolver=None, now=None, language="en-US"):
    settings_box = {"value": settings or make_settings(language=language)}
    store = StateStore(tmp_path / "state.json")
    runner = PollRunner(
        settings_provider=lambda: settings_box["value"],
        language_provider=lambda: settings_box["value"].language,
        api=api,
        store=store,
        target_resolver=resolver or StaticResolver(),
        sender=sender,
        logger=logging.getLogger("test.canvas"),
        now=now or (lambda: NOW),
    )
    return runner, store, settings_box


@pytest.mark.anyio
async def test_initialize_then_unchanged_and_no_targets_short_circuit(tmp_path):
    api = FakeAPI()
    api.courses = [make_course()]
    api.assignments = [make_assignment(due_at=None, submission=None)]
    sender = RecordingSender()
    runner, store, _ = make_runner(tmp_path, api, sender)
    initialized = await runner.run(manual=True)
    assert initialized.status is PollStatus.INITIALIZED
    assert len(initialized.courses) == 1 and sender.sent == []
    state = store.load()
    assert state["initialized"] is True and "201" in state["assignments"]["101"]
    unchanged = await runner.run()
    assert unchanged.status is PollStatus.UNCHANGED and sender.sent == []
    assert store.load()["last_poll_at"] == NOW.isoformat()

    empty_runner, empty_store, _ = make_runner(
        tmp_path / "empty", api, RecordingSender(), settings=make_settings(push_targets=())
    )
    skipped = await empty_runner.run(manual=True)
    assert skipped.status is PollStatus.SKIPPED and skipped.reason == "no_targets"
    assert empty_store.load()["initialized"] is False


@pytest.mark.anyio
async def test_new_update_and_removed_events_commit_only_after_delivery(tmp_path, monkeypatch):
    api = FakeAPI()
    api.courses = [make_course()]
    api.assignments = []
    sender = RecordingSender()
    runner, store, _ = make_runner(tmp_path, api, sender, now=lambda: NOW)
    assert (await runner.run()).status is PollStatus.INITIALIZED

    api.assignments = [make_assignment(due_at=(NOW + timedelta(days=10)).isoformat())]
    created = await runner.run()
    assert created.status is PollStatus.NOTIFIED
    assert len(created.events) == 1 and created.events[0].is_created
    assert len(sender.sent) == 1 and sender.sent[0][0] == TARGET
    assert "🏠 Home" not in sender.sent[0][1].text and "Homework 1" in sender.sent[0][1].text
    assert store.load()["assignments"]["101"]["201"]["name"] == "Homework 1"
    assert (await runner.run()).status is PollStatus.UNCHANGED
    assert len(sender.sent) == 1

    api.assignments = []
    removed = await runner.run()
    assert removed.status is PollStatus.NOTIFIED
    assert removed.events[0].is_removed
    assert "🗑️" in sender.sent[-1][1].text and "Homework 1" in sender.sent[-1][1].text
    assert store.load()["assignments"].get("101", {}) == {}


@pytest.mark.anyio
async def test_reminder_sent_once_after_baseline(tmp_path):
    api = FakeAPI()
    api.courses = [make_course()]
    api.assignments = [make_assignment(due_at=(NOW + timedelta(hours=5)).isoformat())]
    sender = RecordingSender()
    runner, store, _ = make_runner(tmp_path, api, sender)
    result = await runner.run()
    assert result.status is PollStatus.NOTIFIED and result.events == ()
    assert result.reminders == 1
    assert "⏰ Assignment reminders" in sender.sent[0][1].text
    flags = store.load()["assignments"]["101"]["201"]["if_reminded"]
    assert flags == [False, False, True, False, False]
    assert (await runner.run()).status is PollStatus.UNCHANGED
    assert len(sender.sent) == 1


@pytest.mark.anyio
async def test_non_display_metadata_change_commits_without_false_notification(tmp_path):
    api = FakeAPI()
    api.courses = [make_course()]
    assignment = make_assignment(due_at=(NOW + timedelta(days=10)).isoformat())
    api.assignments = [assignment]
    sender = RecordingSender()
    runner, store, _ = make_runner(tmp_path, api, sender)
    assert (await runner.run()).status is PollStatus.INITIALIZED
    assert store.load()["assignments"]["101"]["201"]["has_file"] is False

    assignment.attachments = [{"id": 9, "display_name": "new.pdf"}]
    result = await runner.run()
    assert result.status is PollStatus.UNCHANGED and result.events == () and result.reminders == 0
    assert sender.sent == []
    assert store.load()["assignments"]["101"]["201"]["has_file"] is True
    assert (await runner.run()).status is PollStatus.UNCHANGED
    assert sender.sent == []


@pytest.mark.anyio
async def test_partial_delivery_failure_keeps_old_baseline_and_retries(tmp_path):
    api = FakeAPI()
    api.courses = [make_course()]
    api.assignments = [make_assignment(due_at=(NOW + timedelta(days=10)).isoformat())]
    sender = RecordingSender()
    second = TARGET.replace("user-openid", "other-user")
    resolver = StaticResolver((TARGET, second))
    runner, store, _ = make_runner(tmp_path, api, sender, resolver=resolver)
    assert (await runner.run()).status is PollStatus.INITIALIZED
    api.assignments.append(
        make_assignment(id=202, name="New", due_at=(NOW + timedelta(days=10)).isoformat())
    )
    sender.fail_on = 2  # first target gets the update, second target fails
    failed = await runner.run()
    assert failed.status is PollStatus.FAILED and failed.events
    state = store.load()
    assert "202" not in state["assignments"]["101"]
    assert state["last_error"]
    sender.fail_on = None
    retried = await runner.run(manual=True)
    assert retried.status is PollStatus.NOTIFIED
    assert [umo for umo, _ in sender.sent] == [TARGET, TARGET, second]
    assert "202" in store.load()["assignments"]["101"]
    assert store.load()["last_error"] is None


@pytest.mark.anyio
async def test_fresh_baseline_reminder_failure_can_retry(tmp_path):
    api = FakeAPI()
    api.courses = [make_course()]
    api.assignments = [make_assignment(due_at=(NOW + timedelta(hours=1)).isoformat())]
    sender = RecordingSender()
    sender.fail_on = 1
    runner, store, _ = make_runner(tmp_path, api, sender)
    failed = await runner.run()
    assert failed.status is PollStatus.FAILED
    assert failed.events == ()
    state = store.load()
    assert state["initialized"] is True
    assert state["assignments"]["101"]["201"]["if_reminded"] == [False] * 5
    sender.fail_on = None
    result = await runner.run()
    assert result.status is PollStatus.NOTIFIED
    assert result.reminders == 1
    assert len(sender.sent) == 1
    assert store.load()["assignments"]["101"]["201"]["if_reminded"][3] is True


@pytest.mark.anyio
async def test_config_resolver_and_fetch_failures_do_not_commit_baseline(tmp_path):
    api = FakeAPI()
    sender = RecordingSender()
    bad = make_config(canvas_access_token="", canvas_base_url="https://canvas.example.edu")
    store = StateStore(tmp_path / "state.json")
    runner = PollRunner(
        settings_provider=lambda: load_settings(bad),
        language_provider=lambda: "en-US",
        api=api,
        store=store,
        target_resolver=StaticResolver(),
        sender=sender,
        logger=logging.getLogger("test.canvas"),
        now=lambda: NOW,
    )
    config_error = await runner.run()
    assert config_error.status is PollStatus.FAILED and "token" in config_error.error.lower()
    assert sender.sent == [] and store.load()["initialized"] is False

    resolver = StaticResolver()
    resolver.error = CanvasConfigError("error.config.target_not_private")
    api.error = CanvasConfigError("error.target_offline")
    runner2, store2, _ = make_runner(tmp_path / "resolver", api, sender, resolver=resolver)
    resolver_failure = await runner2.run()
    assert resolver_failure.status is PollStatus.FAILED
    assert (
        resolver_failure.error
        == "Push chats must be QQ Official private chats, not groups or channels."
    )
    assert store2.load()["initialized"] is False

    resolver.error = None
    api.error = RuntimeError("unexpected")
    runner3, store3, _ = make_runner(tmp_path / "fetch", api, sender)
    failure = await runner3.run()
    assert failure.status is PollStatus.FAILED
    assert (
        store3.load()["last_error"]
        == "Canvas operation failed. Check the settings or try again later."
    )
    assert store3.load()["initialized"] is False
    api.error = None
    api.courses = []
    assert (await runner3.run()).status is PollStatus.INITIALIZED


@pytest.mark.anyio
async def test_manual_poll_is_busy_while_lock_held(tmp_path):
    runner, _, _ = make_runner(tmp_path, FakeAPI(), RecordingSender())
    async with runner._lock:
        busy = await runner.run(manual=True)
    assert busy.status is PollStatus.BUSY


@pytest.mark.anyio
async def test_nested_corrupt_state_recovers_on_manual_poll(tmp_path):
    api = FakeAPI()
    api.courses = [make_course()]
    api.assignments = [make_assignment(due_at=None, submission=None)]
    sender = RecordingSender()
    runner, store, _ = make_runner(tmp_path / "state", api, sender)
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    store.path.write_text(
        '{"schema_version": 1, "courses": {"101": {}}, "assignments": {"101": "broken"}}',
        encoding="utf-8",
    )
    result = await runner.run(manual=True)
    assert result.status is PollStatus.INITIALIZED
    state = store.load()
    assert state["initialized"] is True and state["schema_version"] == 1
    assert "201" in state["assignments"]["101"]
    assert len(list(state_dir.glob("state.json.corrupt-*.bak"))) == 1
    assert (await runner.run(manual=True)).status is PollStatus.UNCHANGED


@pytest.mark.anyio
async def test_poll_stage_failure_is_recorded_as_last_error(tmp_path, monkeypatch):
    api = FakeAPI()
    api.courses = [make_course()]
    api.assignments = [make_assignment(due_at=None, submission=None)]
    sender = RecordingSender()
    runner, store, _ = make_runner(tmp_path, api, sender)
    assert (await runner.run()).status is PollStatus.INITIALIZED

    def explode(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr("canvas_lms.poll.runner.collect_reminders", explode)
    failed = await runner.run(manual=True)
    assert failed.status is PollStatus.FAILED
    assert failed.error == "Canvas operation failed. Check the settings or try again later."
    state = store.load()
    assert state["last_error"] == failed.error
    assert state["initialized"] is True and sender.sent == []
