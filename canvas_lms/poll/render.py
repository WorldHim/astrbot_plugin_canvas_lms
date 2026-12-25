"""Localized notification cards and their button payloads."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime, tzinfo

from ..core.records import AssignmentRecord, CourseRecord, FullRecord
from ..core.time import format_remaining_time, parse_datetime
from ..core.utils import get_field
from ..i18n import translate
from ..models import ButtonSpec, Response
from ..renderers.announcement import render_announcement_summary
from ..renderers.assignment import (
    render_assignment_for_event,
    render_assignment_summary,
)
from ..renderers.course import render_course_for_event
from .diff import Event

BATCH_SIZE = 5
_GROUP_ORDER = ("course", "assignment", "announcement")
_GROUP_KEYS = {
    "course": "notify.course_group",
    "assignment": "notify.assignment_group",
    "announcement": "notify.announcement_group",
}


def _render_event_item(
    courses: dict[str, CourseRecord],
    event: Event,
    tz: tzinfo,
    language: str,
) -> str | None:
    old, new = event.diff
    if event.type == "course":
        old_text = render_course_for_event(old, language) if old else ""
        new_text = render_course_for_event(new, language) if new else ""
    elif event.type == "assignment":
        old_text = render_assignment_for_event(old, tz, language) if old else ""
        new_text = render_assignment_for_event(new, tz, language) if new else ""
    else:
        old_text = render_announcement_summary(old, language) if old else ""
        new_text = render_announcement_summary(new, language) if new else ""
    if old_text == new_text:
        return None

    if event.is_created:
        body = translate(language, "event.created", new=new_text)
    elif event.is_removed:
        body = translate(language, "event.removed", old=old_text)
    else:
        body = translate(language, "event.updated", new=new_text, old=old_text)

    if event.type == "course" or event.is_created or event.is_removed:
        return body
    course = courses.get(event.course_id, {})
    code = str(get_field(course, "course_code", "") or "").strip()
    name = str(get_field(course, "name", "") or "").strip()
    label = " ".join(part for part in (code, name) if part)
    return f"{label}: {body}" if label else body


def _int_id(value: object) -> int | None:
    try:
        parsed = int(str(value))
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _event_row(
    event: Event,
    tz: tzinfo,
    language: str,
) -> tuple[ButtonSpec, ...]:
    if event.is_removed:
        return ()
    course_id = _int_id(event.course_id)
    if course_id is None:
        return ()
    new = event.diff[1] or {}
    if event.type == "course":
        name = str(
            new.get("name") or new.get("course_code") or translate(language, "common.unknown")
        )
        return (
            ButtonSpec(
                label=translate(language, "button.details", name=name),
                action="nav",
                data={"argv": ["course", str(course_id)]},
            ),
        )
    item_id = _int_id(event.item_id)
    if item_id is None or event.type not in {"assignment", "announcement"}:
        return ()
    if event.type == "assignment":
        name = str(new.get("name") or translate(language, "common.unknown"))
        argv = ["assignment", str(course_id), str(item_id)]
    else:
        name = str(new.get("title") or translate(language, "common.unknown"))
        argv = ["announcement", str(course_id), str(item_id)]
    buttons = [
        ButtonSpec(
            label=translate(language, "button.details", name=name),
            action="nav",
            data={"argv": argv},
        )
    ]
    if new.get("has_file"):
        buttons.append(
            ButtonSpec(
                label=translate(language, "button.attachments_named", name=name),
                action="attachments",
                data={
                    "type": event.type,
                    "course_id": course_id,
                    "item_id": item_id,
                },
            )
        )
    return tuple(buttons)


def build_notify_responses(
    courses: dict[str, CourseRecord],
    events: list[Event],
    tz: tzinfo,
    language: str,
) -> list[Response]:
    responses: list[Response] = []
    for start in range(0, len(events), BATCH_SIZE):
        batch = events[start : start + BATCH_SIZE]
        groups: dict[str, list[str]] = defaultdict(list)
        action_rows: list[tuple[ButtonSpec, ...]] = []
        for event in batch:
            line = _render_event_item(courses, event, tz, language)
            if line is None:
                continue
            groups[event.type].append(line)
            row = _event_row(event, tz, language)
            if row:
                action_rows.append(row)
        if not groups:
            continue
        blocks = [translate(language, "notify.title")]
        for group_type in _GROUP_ORDER:
            lines = groups.get(group_type)
            if lines:
                blocks.append(translate(language, _GROUP_KEYS[group_type]))
                blocks.extend(f"- {line}" for line in lines)
        responses.append(
            Response(
                text="\n\n".join(blocks),
                action_rows=tuple(action_rows[:BATCH_SIZE]),
            )
        )
    return responses


def build_reminder_responses(
    current: FullRecord,
    reminders: list[tuple[str, str, int]],
    tz: tzinfo,
    language: str,
    now: datetime | None = None,
) -> list[Response]:
    now = now or datetime.now(UTC)
    responses: list[Response] = []
    for start in range(0, len(reminders), BATCH_SIZE):
        batch = reminders[start : start + BATCH_SIZE]
        lines: list[str] = []
        action_rows: list[tuple[ButtonSpec, ...]] = []
        for course_id, assignment_id, _stage in batch:
            assignment: AssignmentRecord | None = current.assignments.get(course_id, {}).get(
                assignment_id
            )
            if assignment is None:
                continue
            due = parse_datetime(assignment.get("due_at"))
            rendered = render_assignment_summary(assignment, tz, language)
            remaining = format_remaining_time(due, language, now)
            lines.append(
                f"- {translate(language, 'reminder.line', assignment=rendered, remaining=remaining)}"
            )
            row: list[ButtonSpec] = []
            numeric_course = _int_id(course_id)
            numeric_item = _int_id(assignment_id)
            if numeric_course is not None and numeric_item is not None:
                name = str(assignment.get("name") or translate(language, "common.unknown"))
                row.append(
                    ButtonSpec(
                        label=translate(language, "button.details", name=name),
                        action="nav",
                        data={
                            "argv": [
                                "assignment",
                                str(numeric_course),
                                str(numeric_item),
                            ]
                        },
                    )
                )
                if assignment.get("has_file"):
                    row.append(
                        ButtonSpec(
                            label=translate(language, "button.attachments_named", name=name),
                            action="attachments",
                            data={
                                "type": "assignment",
                                "course_id": numeric_course,
                                "item_id": numeric_item,
                            },
                        )
                    )
            if row:
                action_rows.append(tuple(row))
        if not lines:
            continue
        responses.append(
            Response(
                text="\n".join([translate(language, "reminder.title"), *lines]),
                action_rows=tuple(action_rows[:BATCH_SIZE]),
            )
        )
    return responses


def render_event(
    courses: dict[str, CourseRecord],
    event: Event,
    tz: tzinfo,
    language: str,
) -> str | None:
    return _render_event_item(courses, event, tz, language)
