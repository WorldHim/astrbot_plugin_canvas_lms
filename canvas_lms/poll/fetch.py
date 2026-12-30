from __future__ import annotations

import asyncio
from collections import defaultdict

from ..api.service import (
    CanvasAPI,
    extract_announcement_files,
    extract_assignment_files,
)
from ..core.records import (
    AnnouncementRecord,
    AssignmentRecord,
    CourseRecord,
    FullRecord,
)
from ..core.utils import get_field
from ..errors import CanvasTimeoutError
from ..settings import Settings

POLL_BUDGET_SECONDS = 120.0


async def fetch_snapshot(
    api: CanvasAPI, settings: Settings, *, time_budget: float = POLL_BUDGET_SECONDS
) -> FullRecord:
    async def fetch() -> FullRecord:
        courses_list = await api.list_courses(settings)
        courses: dict[str, CourseRecord] = {
            str(course.id): CourseRecord(
                name=get_field(course, "name"),
                course_code=get_field(course, "course_code"),
                html_url=get_field(course, "html_url"),
                id=get_field(course, "id"),
            )
            for course in courses_list
        }
        assignments: defaultdict[str, dict[str, AssignmentRecord]] = defaultdict(dict)
        announcements: defaultdict[str, dict[str, AnnouncementRecord]] = defaultdict(dict)

        for course in courses_list:
            course_id = str(course.id)
            for assignment in await api.list_assignments(settings, course.id, course=course):
                submission = getattr(assignment, "submission", {}) or {}
                if not isinstance(submission, dict):
                    submission = {}
                due_at = get_field(assignment, "due_at")
                assignments[course_id][str(assignment.id)] = AssignmentRecord(
                    name=get_field(assignment, "name"),
                    due_at=due_at,
                    html_url=get_field(assignment, "html_url"),
                    submission={
                        "workflow_state": submission.get("workflow_state"),
                        "submitted_at": submission.get("submitted_at"),
                        "grade": submission.get("grade"),
                    },
                    points_possible=get_field(assignment, "points_possible"),
                    grading_type=get_field(assignment, "grading_type"),
                    has_file=bool(extract_assignment_files(assignment)),
                    if_reminded=[due_at is None] * len(settings.remind_hours),
                )
            for topic in await api.list_announcements(settings, course.id, course=course):
                announcements[course_id][str(topic.id)] = AnnouncementRecord(
                    title=get_field(topic, "title"),
                    read_state=get_field(topic, "read_state"),
                    html_url=get_field(topic, "html_url"),
                    has_file=bool(extract_announcement_files(topic)),
                )

        return FullRecord(
            courses=courses,
            assignments=dict(assignments),
            announcements=dict(announcements),
        )

    task = asyncio.create_task(fetch(), name="canvas-snapshot")
    try:
        return await asyncio.wait_for(task, timeout=time_budget)
    except TimeoutError:
        task.cancel()
        raise CanvasTimeoutError() from None
