from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from ..core.records import AssignmentRecord, FullRecord
from ..core.time import parse_datetime

_SUBMITTED_STATES = {"submitted", "graded", "pending_review"}


def _stage_bounds(hours: Sequence[int], grace_days: int) -> list[timedelta]:
    return [timedelta(hours=hour) for hour in hours] + [timedelta(days=-grace_days)]


def _get_reminder_stage(
    assignment: AssignmentRecord,
    hours: Sequence[int],
    grace_days: int,
    now: datetime,
) -> int | None:
    due = parse_datetime(assignment.get("due_at"))
    if due is None:
        return None
    submission = assignment.get("submission") or {}
    if submission and submission.get("workflow_state") in _SUBMITTED_STATES:
        return None

    raw_flags = assignment.get("if_reminded") or []
    flags = list(raw_flags[: len(hours)])
    flags.extend([False] * (len(hours) - len(flags)))
    if all(flags):
        return None

    remaining = due - now
    bounds = _stage_bounds(hours, grace_days)
    for stage in range(len(hours)):
        if flags[stage]:
            continue
        if stage == len(hours) - 1:
            if bounds[stage + 1] <= remaining <= bounds[stage]:
                return stage
        elif bounds[stage + 1] < remaining <= bounds[stage]:
            return stage
    return None


def collect_reminders(
    current: FullRecord,
    hours: Sequence[int],
    grace_days: int,
    now: datetime | None = None,
) -> list[tuple[str, str, int]]:
    now = now or datetime.now(UTC)
    reminders: list[tuple[str, str, int]] = []
    for course_id, assignments in sorted(
        current.assignments.items(), key=lambda pair: str(pair[0])
    ):
        for assignment_id, assignment in sorted(
            assignments.items(), key=lambda pair: str(pair[0])
        ):
            stage = _get_reminder_stage(assignment, hours, grace_days, now)
            if stage is not None:
                reminders.append((course_id, assignment_id, stage))
    return reminders
