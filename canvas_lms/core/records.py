"""Serializable snapshots used by update detection and reminders."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, TypedDict


class CourseRecord(TypedDict):
    name: str | None
    course_code: str | None
    html_url: str | None
    id: int | None


class AssignmentRecord(TypedDict):
    name: str | None
    due_at: str | None
    html_url: str | None
    submission: dict[str, Any] | None
    points_possible: float | None
    grading_type: str | None
    has_file: bool | None
    if_reminded: list[bool]


class AnnouncementRecord(TypedDict):
    title: str | None
    read_state: str | None
    html_url: str | None
    has_file: bool | None


@dataclass(frozen=True, slots=True)
class FullRecord:
    courses: dict[str, CourseRecord]
    assignments: dict[str, dict[str, AssignmentRecord]]
    announcements: dict[str, dict[str, AnnouncementRecord]]

    def to_state(self) -> dict[str, Any]:
        return {
            "courses": self.courses,
            "assignments": self.assignments,
            "announcements": self.announcements,
        }
