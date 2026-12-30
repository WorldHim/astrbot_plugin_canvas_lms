"""Serialized polling that commits a baseline only after successful delivery."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum
from typing import Any, Protocol

from ..api.service import CanvasAPI
from ..core.records import CourseRecord
from ..errors import CanvasError
from ..i18n import translate
from ..models import Response
from ..settings import Settings
from ..storage import StateStore
from .diff import Event, diff
from .fetch import fetch_snapshot
from .reminder import collect_reminders
from .render import build_notify_responses, build_reminder_responses, render_event


class PollStatus(str, Enum):
    SKIPPED = "skipped"
    BUSY = "busy"
    INITIALIZED = "initialized"
    UNCHANGED = "unchanged"
    NOTIFIED = "notified"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class PollResult:
    status: PollStatus
    events: tuple[Event, ...] = ()
    courses: dict[str, CourseRecord] | None = None
    error: str | None = None
    reason: str | None = None
    reminders: int = 0


class TargetResolver(Protocol):
    def resolve(self, targets: tuple[str, ...]) -> tuple[str, ...]: ...


class ResponseSender(Protocol):
    async def send_response(self, umo: str, response: Response) -> bool: ...


class PollRunner:
    def __init__(
        self,
        *,
        settings_provider: Callable[[], Settings],
        language_provider: Callable[[], str],
        api: CanvasAPI,
        store: StateStore,
        target_resolver: TargetResolver,
        sender: ResponseSender,
        logger: logging.Logger | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self._settings_provider = settings_provider
        self._language_provider = language_provider
        self._api = api
        self._store = store
        self._target_resolver = target_resolver
        self._sender = sender
        self._logger = logger or logging.getLogger(__name__)
        self._now = now or (lambda: datetime.now(UTC))
        self._lock = asyncio.Lock()

    async def run(self, manual: bool = False) -> PollResult:
        if manual and self._lock.locked():
            return PollResult(status=PollStatus.BUSY)
        async with self._lock:
            return await self._poll()

    async def _poll(self) -> PollResult:
        try:
            settings = self._settings_provider()
        except CanvasError as error:
            return PollResult(
                status=PollStatus.FAILED,
                error=error.localized(self._language_provider()),
            )
        if not settings.push_targets:
            return PollResult(status=PollStatus.SKIPPED, reason="no_targets")
        try:
            targets = self._target_resolver.resolve(settings.push_targets)
        except CanvasError as error:
            return PollResult(
                status=PollStatus.FAILED,
                error=error.localized(settings.language),
            )
        if not targets:
            return PollResult(status=PollStatus.SKIPPED, reason="no_targets")

        try:
            current = await fetch_snapshot(self._api, settings)
        except CanvasError as error:
            message = error.localized(settings.language)
            await self._store.update(lambda state: state.update(last_error=message))
            self._logger.warning("Canvas poll failed: %s", message)
            return PollResult(status=PollStatus.FAILED, error=message)
        except Exception:  # a poll loop must survive an unexpected adapter bug
            message = translate(settings.language, "error.canvas.unknown")
            await self._store.update(lambda state: state.update(last_error=message))
            self._logger.exception("Unexpected Canvas poll failure")
            return PollResult(status=PollStatus.FAILED, error=message)

        now = self._now()
        try:
            def initialize_or_diff(state: dict[str, Any]) -> tuple[list[Event] | None, bool]:
                if not state.get("initialized"):
                    state.update(current.to_state())
                    state["initialized"] = True
                    state["last_poll_at"] = now.isoformat()
                    state["last_error"] = None
                    return None, False

                for course_id, assignments in current.assignments.items():
                    previous_course = state.get("assignments", {}).get(course_id, {})
                    if not isinstance(previous_course, dict):
                        continue
                    for assignment_id, assignment in assignments.items():
                        old = previous_course.get(assignment_id)
                        if not isinstance(old, dict):
                            continue
                        old_flags = old.get("if_reminded")
                        if (
                            old.get("due_at") == assignment.get("due_at")
                            and isinstance(old_flags, list)
                            and len(old_flags) == len(settings.remind_hours)
                        ):
                            assignment["if_reminded"] = [bool(flag) for flag in old_flags]
                return diff(state, current), True

            events, was_initialized = await self._store.update(initialize_or_diff)
            reminders = collect_reminders(
                current,
                list(settings.remind_hours),
                settings.remind_grace_days,
                now=now,
            )
            if not was_initialized and not reminders:
                self._logger.info("Canvas baseline initialized: %d course(s)", len(current.courses))
                return PollResult(
                    status=PollStatus.INITIALIZED,
                    courses=current.courses,
                )

            events = events or []
            if not events and not reminders:
                await self._store.update(
                    lambda state: state.update(
                        last_poll_at=now.isoformat(),
                        last_error=None,
                    )
                )
                return PollResult(
                    status=PollStatus.UNCHANGED,
                    events=(),
                    courses=current.courses,
                )

            renderable_events = [
                event
                for event in events
                if render_event(current.courses, event, settings.timezone, settings.language)
                is not None
            ]
            responses = build_notify_responses(
                current.courses, renderable_events, settings.timezone, settings.language
            )
            responses.extend(
                build_reminder_responses(
                    current,
                    reminders,
                    settings.timezone,
                    settings.language,
                    now=now,
                )
            )
            if not responses:
                # Only non-display metadata changed (for example an attachment list).
                # Commit the normalized snapshot without claiming a notification.
                def commit_hidden(state: dict[str, Any]) -> None:
                    state.update(current.to_state())
                    state["last_poll_at"] = now.isoformat()
                    state["last_error"] = None

                await self._store.update(commit_hidden)
                return PollResult(
                    status=PollStatus.UNCHANGED,
                    events=(),
                    courses=current.courses,
                )

            failed = False
            for target in targets:
                for response in responses:
                    try:
                        sent = await self._sender.send_response(target, response)
                        if sent is False:
                            failed = True
                    except Exception as error:
                        failed = True
                        message = str(error)
                        if settings.token:
                            message = message.replace(settings.token, "***")
                        self._logger.warning("Canvas delivery failed: %s", message)
            if failed:
                message = translate(settings.language, "error.internal")
                await self._store.update(lambda state: state.update(last_error=message))
                return PollResult(
                    status=PollStatus.FAILED,
                    events=tuple(renderable_events),
                    courses=current.courses,
                    error=message,
                )

            for course_id, assignment_id, stage in reminders:
                current.assignments[course_id][assignment_id]["if_reminded"][stage] = True

            def commit(state: dict[str, Any]) -> None:
                state.update(current.to_state())
                state["last_poll_at"] = now.isoformat()
                state["last_error"] = None

            await self._store.update(commit)
            return PollResult(
                status=PollStatus.NOTIFIED,
                events=tuple(renderable_events),
                courses=current.courses,
                reminders=len(reminders),
            )
        except asyncio.CancelledError:
            raise
        except CanvasError as error:
            message = error.localized(settings.language)
            await self._record_failure(message)
            return PollResult(status=PollStatus.FAILED, error=message)
        except Exception:
            message = translate(settings.language, "error.canvas.unknown")
            self._logger.exception("Unexpected Canvas poll failure")
            await self._record_failure(message)
            return PollResult(status=PollStatus.FAILED, error=message)

    async def _record_failure(self, message: str) -> None:
        try:
            await self._store.update(lambda state: state.update(last_error=message))
        except Exception:
            self._logger.exception("Could not save Canvas poll error")
        self._logger.warning("Canvas poll failed: %s", message)
