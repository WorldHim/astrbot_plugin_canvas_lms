"""Command parsing and the platform-independent command service."""

from __future__ import annotations

import shlex
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .api.service import (
    AssignmentBucket,
    CanvasAPI,
    extract_announcement_files,
    extract_assignment_files,
)
from .attachments import collect_attachments
from .errors import CanvasError
from .i18n import translate
from .models import (
    ActionRows,
    AttachmentOutcome,
    BodyContent,
    ButtonSpec,
    Response,
)
from .poll.runner import PollResult, PollRunner, PollStatus
from .renderers.announcement import (
    render_announcement_detail,
    render_announcement_list_item,
)
from .renderers.assignment import render_assignment_detail, render_assignment_list_item
from .renderers.body import prepare_body_html
from .renderers.course import (
    render_course_detail,
    render_course_list_item,
)
from .renderers.file import render_file_tree
from .settings import Settings

MAX_LIST_BUTTONS = 20
MAX_LIST_ITEMS = 20
_INT_TEXT = "0123456789"
_NAV_SUBCOMMANDS = {
    "user",
    "courses",
    "course",
    "assignments",
    "assignment",
    "announcements",
    "announcement",
    "todo",
    "files",
}


class CommandParseError(Exception):
    def __init__(self, key: str, **params: object) -> None:
        self.key = key
        self.params = params
        super().__init__(key)


@dataclass(frozen=True, slots=True)
class ParsedCommand:
    subcommand: str
    args: dict[str, Any]


def _positive_int(value: object, key: str = "cmd.error.invalid_integer") -> int:
    text = str(value)
    if not text or any(character not in _INT_TEXT for character in text):
        raise CommandParseError(key, value=text)
    number = int(text)
    if number <= 0:
        raise CommandParseError(key, value=text)
    return number


def _expect_arity(name: str, rest: Sequence[str], count: int) -> None:
    if len(rest) < count:
        raise CommandParseError("cmd.error.invalid_usage")
    if len(rest) > count:
        raise CommandParseError("cmd.error.invalid_usage")


def parse_argv(argv: Sequence[str]) -> ParsedCommand:
    """Parse the exact public grammar after the ``canvas`` command name."""
    tokens = list(argv)
    if not tokens:
        return ParsedCommand("user", {})
    name = tokens[0].lower()
    rest = tokens[1:]
    if name in {"help", "--help", "-h"}:
        _expect_arity(name, rest, 0)
        return ParsedCommand("help", {})
    if name in {"user", "courses", "todo", "refresh"}:
        _expect_arity(name, rest, 0)
        return ParsedCommand(name, {})
    if name in {"course", "files", "announcements"}:
        _expect_arity(name, rest, 1)
        return ParsedCommand(name, {"course_id": _positive_int(rest[0])})
    if name in {"assignment", "announcement"}:
        _expect_arity(name, rest, 2)
        return ParsedCommand(
            name,
            {
                "course_id": _positive_int(rest[0]),
                "item_id": _positive_int(rest[1]),
            },
        )
    if name == "assignments":
        course_id: int | None = None
        bucket = AssignmentBucket.ALL.value
        index = 0
        while index < len(rest):
            token = rest[index]
            if token == "--bucket":
                if index + 1 >= len(rest):
                    raise CommandParseError("cmd.error.invalid_bucket", value="")
                bucket = rest[index + 1].lower()
                index += 2
                continue
            if token.startswith("--bucket="):
                bucket = token.split("=", 1)[1].lower()
                index += 1
                continue
            if token.startswith("-"):
                raise CommandParseError("cmd.error.invalid_usage")
            if course_id is not None:
                raise CommandParseError("cmd.error.invalid_usage")
            course_id = _positive_int(token)
            index += 1
        if course_id is None:
            raise CommandParseError("cmd.error.invalid_usage")
        if bucket not in {item.value for item in AssignmentBucket}:
            raise CommandParseError("cmd.error.invalid_bucket", value=bucket)
        return ParsedCommand("assignments", {"course_id": course_id, "bucket": bucket})
    if name == "attachments":
        _expect_arity(name, rest, 3)
        kind = rest[1].lower()
        if kind not in {"assignment", "announcement"}:
            raise CommandParseError("cmd.error.invalid_attachment_kind")
        return ParsedCommand(
            "attachments",
            {
                "course_id": _positive_int(rest[0]),
                "kind": kind,
                "item_id": _positive_int(rest[2]),
            },
        )
    raise CommandParseError("cmd.error.unknown_subcommand", name=tokens[0])


def tokenize_message(message_str: str) -> list[str]:
    """Turn the command text exposed by AstrBot into subcommand arguments."""
    try:
        tokens = shlex.split(message_str, posix=True)
    except ValueError:
        raise CommandParseError("cmd.error.quotes") from None
    if tokens and tokens[0] == "canvas":
        tokens = tokens[1:]
    return tokens


def parse_nav_data(data: object) -> ParsedCommand | None:
    """Validate callback data for a navigation button."""
    if not isinstance(data, Mapping):
        return None
    raw_argv = data.get("argv")
    if not isinstance(raw_argv, (list, tuple)):
        return None
    if not raw_argv or len(raw_argv) > 4:
        return None
    if not all(isinstance(item, str) for item in raw_argv):
        return None
    try:
        parsed = parse_argv(raw_argv)
    except CommandParseError:
        return None
    return parsed if parsed.subcommand in _NAV_SUBCOMMANDS else None


def parse_attachment_data(data: object) -> tuple[int, str, int] | None:
    """Validate callback data for an attachment button."""
    if not isinstance(data, Mapping):
        return None
    kind = data.get("type")
    if kind not in {"assignment", "announcement"}:
        return None
    try:
        course_id = _positive_int(data.get("course_id"))
        item_id = _positive_int(data.get("item_id"))
    except CommandParseError:
        return None
    return course_id, str(kind), item_id


def render_help(language: str) -> str:
    keys = [
        "user",
        "courses",
        "course",
        "assignments",
        "assignment",
        "announcements",
        "announcement",
        "todo",
        "files",
        "attachments",
        "refresh",
        "help",
    ]
    lines = [
        f"🧭 {translate(language, 'cmd.help.title')}",
        translate(language, "cmd.help.usage"),
        translate(language, "cmd.help.default"),
        "",
        *[f"/canvas {translate(language, f'cmd.help.{key}')}" for key in keys],
        "",
        translate(language, "cmd.help.bucket_title"),
        translate(language, "cmd.help.bucket_values"),
        translate(language, "cmd.help.push"),
    ]
    return "\n".join(lines)


def _button(label_key: str, argv: Sequence[str], language: str) -> ButtonSpec:
    return ButtonSpec(
        label=translate(language, label_key),
        action="nav",
        data={"argv": list(argv)},
    )


def _truncated_note(language: str, total: int, shown: int) -> str:
    return translate(
        language,
        "list.truncated",
        remaining=max(total - shown, 0),
        total=total,
    )


def _attachment_button(
    label_key: str,
    kind: str,
    course_id: int,
    item_id: int,
    language: str,
    name: str | None = None,
) -> ButtonSpec:
    label = (
        translate(language, "button.attachments_named", name=name)
        if name
        else translate(language, label_key)
    )
    return ButtonSpec(
        label=label,
        action="attachments",
        data={"type": kind, "course_id": course_id, "item_id": item_id},
    )


class CanvasCommandService:
    def __init__(
        self,
        *,
        config: Mapping[str, object],
        settings_provider: Callable[[], Settings],
        language_provider: Callable[[], str],
        api: CanvasAPI,
        poller: PollRunner,
        temp_dir: Path,
    ) -> None:
        self.config = config
        self._settings_provider = settings_provider
        self._language_provider = language_provider
        self._api = api
        self._poller = poller
        self._temp_dir = Path(temp_dir)

    async def run_text(self, message_str: str) -> Response | AttachmentOutcome:
        language = self._language_provider()
        try:
            argv = tokenize_message(message_str)
        except CommandParseError as error:
            text = translate(language, error.key, **error.params)
            return Response(
                f"⚠️ {translate(language, 'cmd.error.title')}\n{text}\n"
                + translate(language, "cmd.error.usage_hint")
            )
        return await self.run(argv)

    async def run(self, argv: Sequence[str]) -> Response | AttachmentOutcome:
        language = self._language_provider()
        try:
            parsed = parse_argv(argv)
        except CommandParseError as error:
            text = translate(language, error.key, **error.params)
            return Response(
                f"⚠️ {translate(language, 'cmd.error.title')}\n{text}\n"
                + translate(language, "cmd.error.usage_hint")
            )
        if parsed.subcommand == "help":
            return Response(render_help(language))
        if parsed.subcommand == "refresh":
            return await self._refresh(language)
        try:
            settings = self._settings_provider()
        except CanvasError as error:
            return Response(f"⚠️ {error.localized(language)}")
        language = settings.language
        try:
            return await self._dispatch(parsed, settings)
        except CanvasError as error:
            return Response(f"⚠️ {error.localized(language)}")

    async def run_navigation(self, parsed: ParsedCommand) -> Response:
        """Run a validated navigation callback using the same service as text."""
        if parsed.subcommand not in _NAV_SUBCOMMANDS:
            raise ValueError("not a navigation command")
        language = self._language_provider()
        try:
            settings = self._settings_provider()
        except CanvasError as error:
            return Response(f"⚠️ {error.localized(language)}")
        try:
            result = await self._dispatch(parsed, settings)
        except CanvasError as error:
            return Response(f"⚠️ {error.localized(settings.language)}")
        if isinstance(result, AttachmentOutcome):
            raise ValueError("navigation must not run an attachment command")
        return result

    async def fetch_attachments(self, parsed: ParsedCommand) -> Response | AttachmentOutcome:
        language = self._language_provider()
        try:
            settings = self._settings_provider()
        except CanvasError as error:
            return Response(f"⚠️ {error.localized(language)}")
        try:
            return await collect_attachments(
                api=self._api,
                settings=settings,
                course_id=parsed.args["course_id"],
                kind=parsed.args["kind"],
                item_id=parsed.args["item_id"],
                temp_dir=self._temp_dir,
            )
        except CanvasError as error:
            return Response(
                "⚠️ "
                + translate(
                    settings.language,
                    "attachments.fetch_failed",
                    error=error.localized(settings.language),
                )
            )

    async def _refresh(self, language: str) -> Response:
        result: PollResult = await self._poller.run(manual=True)
        if result.status is PollStatus.BUSY:
            return Response(translate(language, "refresh.busy"))
        if result.status is PollStatus.SKIPPED:
            return Response(translate(language, "refresh.no_targets"))
        if result.status is PollStatus.INITIALIZED:
            return Response(
                translate(
                    language,
                    "refresh.initialized",
                    courses=len(result.courses or {}),
                )
            )
        if result.status is PollStatus.UNCHANGED:
            return Response(translate(language, "refresh.unchanged"))
        if result.status is PollStatus.NOTIFIED:
            return Response(
                translate(
                    language,
                    "refresh.notified",
                    changes=len(result.events),
                    reminders=result.reminders,
                )
            )
        return Response(
            translate(
                language,
                "refresh.failed",
                error=result.error or translate(language, "error.canvas.unknown"),
            )
        )

    async def _dispatch(
        self, parsed: ParsedCommand, settings: Settings
    ) -> Response | AttachmentOutcome:
        name = parsed.subcommand
        args = parsed.args
        if name == "attachments":
            return await self.fetch_attachments(parsed)
        if name == "user":
            user = await self._api.get_current_user(settings)
            text = "\n".join(
                [
                    translate(settings.language, "user.greeting", name=user.name),
                    translate(settings.language, "user.id", id=user.id),
                    translate(settings.language, "user.quick_actions"),
                ]
            )
            rows: ActionRows = (
                (
                    _button("button.courses", ["courses"], settings.language),
                    _button("button.todo", ["todo"], settings.language),
                ),
            )
            return Response(text, rows)
        if name == "courses":
            return await self._courses(settings)
        if name == "course":
            return await self._course(settings, args["course_id"])
        if name == "assignments":
            return await self._assignments(settings, args["course_id"], args["bucket"])
        if name == "assignment":
            return await self._assignment(settings, args["course_id"], args["item_id"])
        if name == "announcements":
            return await self._announcements(settings, args["course_id"])
        if name == "announcement":
            return await self._announcement(settings, args["course_id"], args["item_id"])
        if name == "todo":
            return await self._todo(settings)
        if name == "files":
            return await self._files(settings, args["course_id"])
        return Response(translate(settings.language, "cmd.error.invalid_usage"))

    async def _courses(self, settings: Settings) -> Response:
        language = settings.language
        courses = await self._api.list_courses(settings)
        if not courses:
            return Response(translate(language, "courses.empty"))
        lines = [translate(language, "courses.title"), ""]
        buttons: list[ButtonSpec] = []
        visible = courses[:MAX_LIST_ITEMS]
        for index, course in enumerate(visible, 1):
            lines.append(render_course_list_item(course, index, language))
            if index <= MAX_LIST_BUTTONS:
                buttons.append(
                    ButtonSpec(
                        label=str(index),
                        action="nav",
                        data={"argv": ["course", str(course.id)]},
                    )
                )
        if len(courses) > len(visible):
            lines.extend(["", _truncated_note(language, len(courses), len(visible))])
        rows: list[tuple[ButtonSpec, ...]] = [
            tuple(buttons[start : start + 5]) for start in range(0, len(buttons), 5)
        ]
        rows.append((_button("button.home", ["user"], language),))
        return Response("\n".join(lines), tuple(rows))

    async def _course(self, settings: Settings, course_id: int) -> Response:
        language = settings.language
        course = await self._api.get_course(settings, course_id)
        text = render_course_detail(course, language)
        rows: ActionRows = (
            (
                _button(
                    "button.assignment_list",
                    ["assignments", str(course_id)],
                    language,
                ),
                _button(
                    "button.announcement_list",
                    ["announcements", str(course_id)],
                    language,
                ),
                _button("button.files", ["files", str(course_id)], language),
                _button("button.back_course", ["courses"], language),
            ),
        )
        return Response(text, rows)

    async def _assignments(self, settings: Settings, course_id: int, bucket: str) -> Response:
        language = settings.language
        assignments = await self._api.list_assignments(
            settings, course_id, AssignmentBucket(bucket)
        )
        if not assignments:
            return Response(translate(language, "assignments.empty"))
        lines = [translate(language, "assignments.title"), ""]
        buttons: list[ButtonSpec] = []
        visible = assignments[:MAX_LIST_ITEMS]
        for index, assignment in enumerate(visible, 1):
            lines.append(
                render_assignment_list_item(assignment, index, settings.timezone, language)
            )
            if index <= MAX_LIST_BUTTONS:
                buttons.append(
                    ButtonSpec(
                        label=str(index),
                        action="nav",
                        data={
                            "argv": [
                                "assignment",
                                str(course_id),
                                str(assignment.id),
                            ]
                        },
                    )
                )
        if len(assignments) > len(visible):
            lines.extend(["", _truncated_note(language, len(assignments), len(visible))])
        rows: list[tuple[ButtonSpec, ...]] = [
            tuple(buttons[start : start + 5]) for start in range(0, len(buttons), 5)
        ]
        rows.append(
            (
                _button(
                    "button.back_course",
                    ["course", str(course_id)],
                    language,
                ),
            )
        )
        return Response("\n".join(lines), tuple(rows))

    async def _assignment(self, settings: Settings, course_id: int, assignment_id: int) -> Response:
        language = settings.language
        assignment = await self._api.get_assignment(settings, course_id, assignment_id)
        lines = [render_assignment_detail(assignment, settings.timezone, language)]
        files = extract_assignment_files(assignment)
        if files:
            lines.append(
                translate(
                    language,
                    "assignment.attachments_hint",
                    course_id=course_id,
                    assignment_id=assignment_id,
                )
            )
        buttons = [
            _button(
                "button.back_assignments",
                ["assignments", str(course_id)],
                language,
            ),
            _button(
                "button.back_course",
                ["course", str(course_id)],
                language,
            ),
        ]
        if files:
            buttons.append(
                _attachment_button(
                    "button.attachment",
                    "assignment",
                    course_id,
                    assignment_id,
                    language,
                    str(getattr(assignment, "name", "") or ""),
                )
            )
        body_html = prepare_body_html(getattr(assignment, "description", None))
        body = (
            BodyContent(
                html=body_html,
                base_url=str(getattr(assignment, "html_url", "") or ""),
            )
            if body_html
            else None
        )
        return Response("\n".join(lines), (tuple(buttons),), body)

    async def _announcements(self, settings: Settings, course_id: int) -> Response:
        language = settings.language
        announcements = await self._api.list_announcements(settings, course_id)
        if not announcements:
            return Response(translate(language, "announcements.empty"))
        lines = [translate(language, "announcements.title"), ""]
        buttons: list[ButtonSpec] = []
        visible = announcements[:MAX_LIST_ITEMS]
        for index, announcement in enumerate(visible, 1):
            lines.append(render_announcement_list_item(announcement, index, language))
            if index <= MAX_LIST_BUTTONS:
                buttons.append(
                    ButtonSpec(
                        label=str(index),
                        action="nav",
                        data={
                            "argv": [
                                "announcement",
                                str(course_id),
                                str(announcement.id),
                            ]
                        },
                    )
                )
        if len(announcements) > len(visible):
            lines.extend(["", _truncated_note(language, len(announcements), len(visible))])
        rows: list[tuple[ButtonSpec, ...]] = [
            tuple(buttons[start : start + 5]) for start in range(0, len(buttons), 5)
        ]
        rows.append(
            (
                _button(
                    "button.back_course",
                    ["course", str(course_id)],
                    language,
                ),
            )
        )
        return Response("\n".join(lines), tuple(rows))

    async def _announcement(self, settings: Settings, course_id: int, topic_id: int) -> Response:
        language = settings.language
        announcement = await self._api.get_announcement(settings, course_id, topic_id)
        if announcement is None:
            return Response(translate(language, "announcement.not_found"))
        lines = [render_announcement_detail(announcement, language)]
        files = extract_announcement_files(announcement)
        if files:
            lines.append(
                translate(
                    language,
                    "announcement.attachments_hint",
                    course_id=course_id,
                    topic_id=topic_id,
                )
            )
        buttons = [
            _button(
                "button.back_announcements",
                ["announcements", str(course_id)],
                language,
            ),
            _button(
                "button.back_course",
                ["course", str(course_id)],
                language,
            ),
        ]
        if files:
            buttons.append(
                _attachment_button(
                    "button.attachment",
                    "announcement",
                    course_id,
                    topic_id,
                    language,
                    str(getattr(announcement, "title", "") or ""),
                )
            )
        body_html = prepare_body_html(getattr(announcement, "message", None))
        body = (
            BodyContent(
                html=body_html,
                base_url=str(getattr(announcement, "html_url", "") or ""),
            )
            if body_html
            else None
        )
        return Response("\n".join(lines), (tuple(buttons),), body)

    async def _todo(self, settings: Settings) -> Response:
        language = settings.language
        todo = await self._api.list_todo(settings)
        assignments: list[tuple[dict[str, Any], Any]] = []
        for item in todo:
            assignment = getattr(item, "assignment", None)
            if isinstance(assignment, dict) and "id" in assignment:
                assignments.append((assignment, item))
        if not assignments:
            return Response(translate(language, "todo.empty"))
        lines = [translate(language, "todo.title"), ""]
        buttons: list[ButtonSpec] = []
        visible = assignments[:MAX_LIST_ITEMS]
        for index, (assignment, _item) in enumerate(visible, 1):
            lines.append(
                render_assignment_list_item(assignment, index, settings.timezone, language)
            )
            course_id = assignment.get("course_id")
            if index <= MAX_LIST_BUTTONS and course_id is not None:
                buttons.append(
                    ButtonSpec(
                        label=str(index),
                        action="nav",
                        data={
                            "argv": [
                                "assignment",
                                str(course_id),
                                str(assignment["id"]),
                            ]
                        },
                    )
                )
        if len(assignments) > len(visible):
            lines.extend(["", _truncated_note(language, len(assignments), len(visible))])
        rows: list[tuple[ButtonSpec, ...]] = [
            tuple(buttons[start : start + 5]) for start in range(0, len(buttons), 5)
        ]
        rows.append((_button("button.home", ["user"], language),))
        return Response("\n".join(lines), tuple(rows))

    async def _files(self, settings: Settings, course_id: int) -> Response:
        language = settings.language
        roots = await self._api.get_course_files(settings, course_id)
        page_url = f"{settings.base_url}/courses/{course_id}/files"
        lines = [
            translate(language, "files.title"),
            translate(language, "course.files_url", url=page_url),
            "",
        ]
        tree = render_file_tree(roots, language) if roots else ""
        lines.append(tree or translate(language, "files.empty"))
        rows: ActionRows = (
            (
                _button(
                    "button.back_course",
                    ["course", str(course_id)],
                    language,
                ),
            ),
        )
        return Response("\n".join(lines), rows)
