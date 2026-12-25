from __future__ import annotations

from datetime import tzinfo
from typing import Any

from ..core.time import format_datetime, parse_datetime
from ..core.utils import get_field
from ..i18n import translate


def _submission_status(assignment: Any, tz: tzinfo, language: str) -> str:
    submission = get_field(assignment, "submission")
    if submission is not None:
        state = get_field(submission, "workflow_state")
        if state == "graded":
            grade = get_field(submission, "grade")
            if grade is None:
                return translate(language, "assignment.graded_plain")
            points = get_field(assignment, "points_possible")
            grading_type = get_field(assignment, "grading_type")
            if grading_type == "points" and isinstance(points, (int, float)):
                return translate(
                    language,
                    "assignment.graded_points",
                    grade=grade,
                    points=float(points),
                )
            return translate(language, "assignment.graded", grade=grade)
        if state and state != "unsubmitted":
            submitted_at = parse_datetime(get_field(submission, "submitted_at"))
            if submitted_at is not None:
                return translate(
                    language,
                    "assignment.submitted",
                    date=format_datetime(submitted_at, tz, language),
                )
    due = parse_datetime(get_field(assignment, "due_at"))
    if due is None:
        return translate(language, "assignment.no_due")
    return translate(
        language,
        "assignment.due",
        date=format_datetime(due, tz, language),
    )


def render_assignment_summary(assignment: Any, tz: tzinfo, language: str) -> str:
    name = str(get_field(assignment, "name", "") or "").strip() or translate(
        language, "common.unknown"
    )
    return f"{name} — {_submission_status(assignment, tz, language)}"


def render_assignment_list_item(assignment: Any, index: int, tz: tzinfo, language: str) -> str:
    assignment_id = get_field(assignment, "id", "")
    summary = render_assignment_summary(assignment, tz, language)
    url = str(get_field(assignment, "html_url", "") or "").strip()
    lines = [f"{index}. [ID {assignment_id}] {summary}"]
    if url:
        lines.append(f"   {url}")
    return "\n".join(lines)


def render_assignment_detail(assignment: Any, tz: tzinfo, language: str) -> str:
    assignment_id = get_field(assignment, "id", "")
    url = str(get_field(assignment, "html_url", "") or "").strip()
    lines = [
        f"📝 {render_assignment_summary(assignment, tz, language)}",
        translate(language, "assignment.id", id=assignment_id),
    ]
    if url:
        lines.append(translate(language, "course.url", url=url))
    return "\n".join(lines)


def render_assignment_for_event(assignment: Any, tz: tzinfo, language: str) -> str:
    summary = render_assignment_summary(assignment, tz, language)
    url = str(get_field(assignment, "html_url", "") or "").strip()
    return f"{summary}\n{url}" if url else summary
