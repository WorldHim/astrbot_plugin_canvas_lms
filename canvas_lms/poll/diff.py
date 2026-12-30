from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..core.records import FullRecord
from ..core.utils import get_field

IGNORE_ITEM = frozenset({"read_state", "if_reminded"})


@dataclass(slots=True)
class Event:
    course_id: str
    item_id: str | None
    type: str
    diff: tuple[Any, Any]

    @property
    def is_created(self) -> bool:
        return self.diff[0] is None

    @property
    def is_removed(self) -> bool:
        return self.diff[1] is None


def _compare(
    obj: dict[str, Any] | None,
    ignore: frozenset[str] = frozenset(),
) -> dict[str, Any] | None:
    if not isinstance(obj, dict):
        return None
    return {key: value for key, value in obj.items() if key not in ignore}


def _diff_items(
    last: dict[str, dict[str, Any]],
    current: dict[str, dict[str, Any]],
    object_type: str,
    ignore: frozenset[str] = IGNORE_ITEM,
) -> list[Event]:
    events: list[Event] = []
    if not isinstance(last, dict):
        last = {}
    if not isinstance(current, dict):
        current = {}
    for course_id in sorted(set(current) | set(last), key=str):
        previous_items = last.get(course_id, {})
        current_items = current.get(course_id, {})
        if not isinstance(previous_items, dict):
            previous_items = {}
        if not isinstance(current_items, dict):
            current_items = {}
        for item_id in sorted(set(previous_items) | set(current_items), key=str):
            previous = previous_items.get(item_id)
            item = current_items.get(item_id)
            if _compare(previous, ignore) != _compare(item, ignore):
                events.append(
                    Event(
                        course_id=course_id,
                        item_id=item_id,
                        type=object_type,
                        diff=(previous, item),
                    )
                )
    return events


def diff(last: dict[str, Any], current: FullRecord) -> list[Event]:
    events: list[Event] = []
    last_courses = last.get("courses", {})
    if not isinstance(last_courses, dict):
        last_courses = {}
    for course_id in sorted(set(last_courses) | set(current.courses), key=str):
        previous = last_courses.get(course_id)
        course = current.courses.get(course_id)
        if previous != course:
            events.append(
                Event(
                    course_id=course_id,
                    item_id=None,
                    type="course",
                    diff=(previous, course),
                )
            )

    last_assignments = last.get("assignments", {})
    if not isinstance(last_assignments, dict):
        last_assignments = {}
    events.extend(_diff_items(last_assignments, current.assignments, "assignment"))

    last_announcements = last.get("announcements", {})
    if not isinstance(last_announcements, dict):
        last_announcements = {}
    events.extend(_diff_items(last_announcements, current.announcements, "announcement"))

    return [
        event for event in events if event.course_id in current.courses or event.type == "course"
    ]


def record_field(record: Any, name: str, default: Any = None) -> Any:
    return get_field(record, name, default)
