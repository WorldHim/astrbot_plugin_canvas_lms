from __future__ import annotations

import asyncio
from datetime import timedelta, timezone
from types import SimpleNamespace
from typing import Any

from canvas_lms.models import Response
from canvas_lms.settings import Settings

TOKEN = "tok-secret"
TARGET = "qqbot:FriendMessage:user-openid"
TZ = timezone(timedelta(hours=8))


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "base_url": "https://canvas.example.edu",
        "token": TOKEN,
        "timezone": TZ,
        "poll_interval_minutes": 5,
        "remind_hours": (24, 12, 6, 3, 0),
        "remind_grace_days": 90,
        "language": "zh-CN",
        "push_targets": (TARGET,),
        "allow_users": ("user-openid",),
        "allow_sessions": (),
    }
    values.update(overrides)
    return Settings(**values)


def make_config(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "canvas_base_url": "https://canvas.example.edu/",
        "canvas_access_token": TOKEN,
        "canvas_push_targets": [TARGET],
        "canvas_allow_users": ["user-openid"],
        "canvas_allow_sessions": [],
        "language": "zh-CN",
        "canvas_poll_interval_minutes": 5,
        "canvas_remind_hours": [24, 12, 6, 3, 0],
        "canvas_remind_grace_days": 90,
    }
    values.update(overrides)
    return values


class FakeAPI:
    """Configurable async stand-in for CanvasAPI."""

    def __init__(self) -> None:
        self.user = SimpleNamespace(name="Alice", id=42)
        self.courses: list[Any] = []
        self.course: Any = None
        self.assignments: list[Any] = []
        self.assignment: Any = None
        self.announcements: list[Any] = []
        self.announcement: Any = None
        self.todo: list[Any] = []
        self.files: list[Any] = []
        self.assignment_files: list[Any] = []
        self.announcement_files: list[Any] = []
        self.downloads: dict[int, Any] = {}
        self.file_names: dict[int, str] = {}
        self.download_calls: list[int] = []
        self.error: Exception | None = None
        self.delay: float = 0.0
        self.list_courses_calls = 0
        self.get_course_calls = 0
        self.list_assignments_calls: list[int] = []
        self.list_announcements_calls: list[int] = []

    def _check(self) -> None:
        if self.error is not None:
            raise self.error

    async def _wait(self) -> None:
        if self.delay:
            await asyncio.sleep(self.delay)

    async def get_current_user(self, settings: Settings) -> Any:
        self._check()
        return self.user

    async def list_courses(self, settings: Settings) -> list[Any]:
        self._check()
        self.list_courses_calls += 1
        await self._wait()
        return self.courses

    async def get_course(self, settings: Settings, course_id: int) -> Any:
        self._check()
        self.get_course_calls += 1
        return self.course

    async def list_assignments(
        self, settings: Settings, course_id: int, bucket: Any = None, *, course: Any = None
    ) -> list[Any]:
        self._check()
        self.last_bucket = bucket
        self.list_assignments_calls.append(course_id)
        await self._wait()
        return self.assignments

    async def get_assignment(
        self, settings: Settings, course_id: int, assignment_id: int, *, course: Any = None
    ) -> Any:
        self._check()
        return self.assignment

    async def list_announcements(
        self, settings: Settings, course_id: int, *, course: Any = None
    ) -> list[Any]:
        self._check()
        self.list_announcements_calls.append(course_id)
        await self._wait()
        return self.announcements

    async def get_announcement(
        self, settings: Settings, course_id: int, topic_id: int, *, course: Any = None
    ) -> Any:
        self._check()
        return self.announcement

    async def list_todo(self, settings: Settings) -> list[Any]:
        self._check()
        return self.todo

    async def get_course_files(self, settings: Settings, course_id: int) -> list[Any]:
        self._check()
        return self.files

    async def get_assignment_files(
        self, settings: Settings, course_id: int, item_id: int
    ) -> list[Any]:
        self._check()
        return self.assignment_files

    async def get_announcement_files(
        self, settings: Settings, course_id: int, item_id: int
    ) -> list[Any]:
        self._check()
        return self.announcement_files

    async def download_file_bytes(self, settings: Settings, file_id: int, max_bytes: int) -> Any:
        self._check()
        self.download_calls.append(file_id)
        data = self.downloads.get(file_id)
        if isinstance(data, Exception):
            raise data
        if data == "TOO_BIG":
            data = None
        if data is not None and len(data) > max_bytes:
            data = None
        file_obj = SimpleNamespace(display_name=self.file_names.get(file_id, f"file-{file_id}.txt"))
        return file_obj, data


class FakePoller:
    def __init__(self, result: Any) -> None:
        self.result = result
        self.calls: list[bool] = []

    async def run(self, manual: bool = False) -> Any:
        self.calls.append(manual)
        return self.result


class RecordingSender:
    def __init__(self) -> None:
        self.sent: list[tuple[str, Response]] = []
        self.fail_on: int | None = None
        self.calls = 0

    async def send_response(self, umo: str, response: Response) -> bool:
        self.calls += 1
        if self.fail_on is not None and self.calls == self.fail_on:
            return False
        self.sent.append((umo, response))
        return True


class StaticResolver:
    def __init__(self, targets: tuple[str, ...] | None = None) -> None:
        self.targets = targets
        self.error: Exception | None = None

    def resolve(self, targets: tuple[str, ...]) -> tuple[str, ...]:
        if self.error is not None:
            raise self.error
        return self.targets if self.targets is not None else targets


def make_course(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "id": 101,
        "name": "Algorithms",
        "course_code": "CS101",
        "html_url": "https://canvas.example.edu/courses/101",
        "term": {"name": "Fall 2026"},
        "teachers": [{"display_name": "Ada"}, {"display_name": "Grace"}],
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def make_assignment(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "id": 201,
        "name": "Homework 1",
        "description": "<p>Read chapter one.</p>",
        "due_at": "2026-12-26T00:00:00Z",
        "html_url": "https://canvas.example.edu/courses/101/assignments/201",
        "submission": {"workflow_state": "unsubmitted", "submitted_at": None, "grade": None},
        "points_possible": 10,
        "grading_type": "points",
        "attachments": [],
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def make_announcement(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "id": 301,
        "title": "Welcome",
        "message": "<p>Hello students.</p>",
        "html_url": "https://canvas.example.edu/courses/101/discussion_topics/301",
        "read_state": "unread",
        "is_announcement": True,
        "attachments": [],
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def snapshot(assignments: dict[str, Any] | None = None, courses: dict[str, Any] | None = None):
    from canvas_lms.core.records import FullRecord

    return FullRecord(
        courses=courses if courses is not None else {},
        assignments=assignments if assignments is not None else {},
        announcements={},
    )
