"""AstrBot-facing delivery, platform checks, and body rendering.

The plugin primarily targets QQ Official private (C2C) chats.  It uses
AstrBot's portable message components and context APIs only; botpy calls and
message uploads stay inside AstrBot's QQ Official adapter.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

import astrbot.api.message_components as Comp
from astrbot.api.event import MessageChain

from .api.service import CanvasAPI
from .errors import CanvasConfigError, CanvasError
from .i18n import translate
from .models import (
    AttachmentOutcome,
    BodyContent,
    ButtonSpec,
    FileLink,
    Response,
)
from .renderers.body import (
    RENDER_TEMPLATE,
    inline_canvas_images,
)
from .settings import Settings

MAX_TEXT_CHARS = 3000
QQ_MAX_BUTTON_ROWS = 5
QQ_MAX_BUTTONS_PER_ROW = 5
QQ_MAX_LABEL_CHARS = 10
QQ_OFFICIAL_PLATFORMS = {"qq_official", "qq_official_webhook"}
BODY_RENDER_TIMEOUT = 30.0
SEND_ITERVAL_SECONDS = 0.5
ACTION_TIMEOUT_SECONDS = 24 * 60 * 60


def split_text(text: str, limit: int = MAX_TEXT_CHARS) -> list[str]:
    """Split on line boundaries, only breaking a line when it alone is too long."""
    if not text:
        return [""]
    if limit <= 0:
        return [text]
    chunks: list[str] = []
    current = ""
    for line in text.splitlines(keepends=True):
        while len(line) > limit:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(line[:limit])
            line = line[limit:]
        if len(current) + len(line) > limit:
            chunks.append(current)
            current = line
        else:
            current += line
    if current or not chunks:
        chunks.append(current)
    return chunks


class AstrBotTargetResolver:
    """Accept only online QQ Official adapters and FriendMessage (C2C) UMOs."""

    def __init__(self, context: Any) -> None:
        self.context = context

    def resolve(self, targets: tuple[str, ...]) -> tuple[str, ...]:
        resolved: list[str] = []
        for target in targets:
            parts = target.split(":", 2)
            if len(parts) != 3 or not all(part.strip() for part in parts):
                raise CanvasConfigError("error.config.target_invalid")
            platform_id, message_type, _session_id = parts
            if message_type != "FriendMessage":
                raise CanvasConfigError("error.config.target_not_private")
            platform = self.context.get_platform_inst(platform_id)
            if platform is None:
                raise CanvasConfigError("error.config.target_offline")
            metadata = platform.meta()
            if getattr(metadata, "name", None) not in QQ_OFFICIAL_PLATFORMS:
                raise CanvasConfigError("error.config.target_not_official")
            resolved.append(target)
        return tuple(resolved)


def _callback_command(button: ButtonSpec) -> str:
    if button.action == "nav":
        argv = button.data.get("argv", [])
        if isinstance(argv, (list, tuple)):
            return "/canvas " + " ".join(str(item) for item in argv)
    if button.action == "attachments":
        return "/canvas attachments {course_id} {kind} {item_id}".format(
            course_id=button.data.get("course_id", ""),
            kind=button.data.get("type", ""),
            item_id=button.data.get("item_id", ""),
        )
    return ""


def build_action_rows(
    rows: tuple[tuple[ButtonSpec, ...], ...],
    logger: logging.Logger | None = None,
) -> list[Comp.ActionRow]:
    """Convert domain buttons to QQ-safe AstrBot ActionRows.

    QQ Official requires unique button IDs in one keyboard and limits labels,
    rows, and row widths.  IDs carry a unique suffix; the callback handler
    matches the ``canvas_lms:nav:`` / ``canvas_lms:att:`` prefixes.
    """
    log = logger or logging.getLogger(__name__)
    if len(rows) > QQ_MAX_BUTTON_ROWS:
        log.warning("Canvas keyboard has too many rows; extra buttons are omitted")
    result: list[Comp.ActionRow] = []
    for row_index, row in enumerate(rows[:QQ_MAX_BUTTON_ROWS]):
        if not row:
            continue
        if len(row) > QQ_MAX_BUTTONS_PER_ROW:
            log.warning("Canvas keyboard row has too many buttons; extras are omitted")
        buttons: list[Comp.Button] = []
        hints: list[str] = []
        for column_index, spec in enumerate(row[:QQ_MAX_BUTTONS_PER_ROW]):
            if spec.action == "nav":
                prefix = "canvas_lms:nav"
                argv = spec.data.get("argv")
                if not isinstance(argv, (list, tuple)) or not all(
                    isinstance(item, str) for item in argv
                ):
                    continue
                payload: Any = {"argv": list(argv)}
                style = Comp.Button.Style.PRIMARY
            elif spec.action == "attachments":
                prefix = "canvas_lms:att"
                payload = {
                    "type": spec.data.get("type"),
                    "course_id": spec.data.get("course_id"),
                    "item_id": spec.data.get("item_id"),
                }
                style = Comp.Button.Style.DEFAULT
            else:
                continue
            label = (spec.label or "…").strip()[:QQ_MAX_LABEL_CHARS] or "…"
            button_id = f"{prefix}:r{row_index}c{column_index}"
            buttons.append(
                Comp.Button(
                    id=button_id,
                    label=label,
                    action=Comp.Button.CallbackAction(data=payload),
                    style=style,
                )
            )
            hint = _callback_command(spec)
            if hint:
                hints.append(hint)
        if buttons:
            result.append(
                Comp.ActionRow(
                    buttons=buttons,
                    fallback_text=" | ".join(hints) or None,
                    action_timeout=ACTION_TIMEOUT_SECONDS,
                )
            )
    return result


class AstrBotBodyRenderer:
    def __init__(
        self,
        html_render: Callable[..., Any],
        api: CanvasAPI,
        logger: logging.Logger,
    ) -> None:
        self._html_render = html_render
        self._api = api
        self._logger = logger

    async def render(
        self, body: BodyContent, settings: Settings, umo: str | None = None
    ) -> str | None:
        async def fetch(file_id: int, max_bytes: int) -> bytes | None:
            try:
                _file, data = await self._api.download_file_bytes(
                    settings, file_id, max_bytes=max_bytes
                )
            except CanvasError:
                return None
            return data

        try:
            document = await inline_canvas_images(
                body.html,
                canvas_base_url=settings.base_url,
                base_url=body.base_url or settings.base_url + "/",
                fetch_file=fetch,
            )
            render_task = asyncio.create_task(
                self._html_render(
                    RENDER_TEMPLATE,
                    {"canvas_html": document},
                    return_url=True,
                    options={"full_page": True},
                    umo=umo,
                ),
                name="canvas-body-render",
            )
            try:
                rendered = await asyncio.wait_for(
                    render_task,
                    timeout=BODY_RENDER_TIMEOUT,
                )
            except TimeoutError:
                render_task.cancel()
                raise
        except Exception as error:
            self._logger.warning("Canvas body render failed: %s", error)
            return None
        return rendered.strip() if isinstance(rendered, str) and rendered.strip() else None


def _image_component(reference: str) -> Comp.Image:
    if reference.startswith(("http://", "https://")):
        return Comp.Image.fromURL(reference)
    return Comp.Image(file=reference)


class AstrBotMessenger:
    """Send portable responses through ``Context.send_message``."""

    def __init__(
        self,
        *,
        context: Any,
        settings_provider: Callable[[], Settings],
        language_provider: Callable[[], str],
        body_renderer: AstrBotBodyRenderer,
        logger: logging.Logger,
    ) -> None:
        self.context = context
        self._settings_provider = settings_provider
        self._language_provider = language_provider
        self._body_renderer = body_renderer
        self._logger = logger
        self._sleep = asyncio.sleep
        self._wait_before_send = False

    async def _send_chain(self, umo: str, chain: MessageChain) -> bool:
        if self._wait_before_send:
            await self._sleep(SEND_ITERVAL_SECONDS)
        self._wait_before_send = True
        try:
            sent = await self.context.send_message(umo, chain)
        except Exception as error:
            self._logger.warning(
                "Canvas message delivery failed: %s",
                self._safe_error(error),
            )
            return False
        if sent is False:
            self._logger.warning("Canvas message delivery found no platform for the session")
            return False
        return True

    def _safe_error(self, error: Exception) -> str:
        """Keep delivery diagnostics useful without echoing a configured secret."""
        message = str(error)
        try:
            token = self._settings_provider().token
        except Exception:
            return type(error).__name__
        return message.replace(token, "***") if token else type(error).__name__

    async def send_response(
        self, umo: str, response: Response, *, continue_sending: bool = False
    ) -> bool:
        if not continue_sending:
            self._wait_before_send = False
        image_reference: str | None = None
        failure_note: str | None = None
        message_text = response.text
        if response.body is not None:
            settings = self._settings_provider()
            image_reference = await self._body_renderer.render(response.body, settings, umo)
            if image_reference is None:
                failure_note = translate(settings.language, "body.render_failed")
        if failure_note:
            message_text = f"{message_text}\n{failure_note}".strip()
        chunks = split_text(message_text)

        action_rows = build_action_rows(response.action_rows, self._logger)
        for index, chunk in enumerate(chunks):
            chain = MessageChain().message(chunk)
            if index == len(chunks) - 1:
                chain.chain.extend(action_rows)
            if not await self._send_chain(umo, chain):
                return False

        if image_reference is not None:
            chain = MessageChain()
            chain.chain.append(_image_component(image_reference))
            if not await self._send_chain(umo, chain):
                return False
        return True

    async def send_attachments(self, umo: str, outcome: AttachmentOutcome) -> bool:
        language = self._language_provider()
        fallback: list[FileLink] = list(outcome.fallback)
        delivered = False
        self._wait_before_send = False
        try:
            if outcome.notice:
                delivered = await self.send_response(
                    umo, Response(outcome.notice), continue_sending=True
                )
                return delivered
            for file in outcome.files:
                chain = MessageChain()
                chain.chain.append(Comp.File(name=file.name, file=str(file.path)))
                sent = await self._send_chain(umo, chain)
                if sent:
                    delivered = True
                elif file.url:
                    fallback.append(FileLink(name=file.name, url=file.url))
            if fallback:
                lines = [translate(language, "attachments.fallback_heading")]
                lines.extend(
                    translate(
                        language,
                        "attachments.link_line",
                        name=link.name,
                        url=link.url,
                    )
                    for link in fallback
                    if link.url
                )
                if len(lines) > 1:
                    delivered = (
                        await self.send_response(
                            umo,
                            Response("\n\n".join(lines)),
                            continue_sending=True,
                        )
                    ) or delivered
            return delivered
        finally:
            for file in outcome.files:
                try:
                    file.path.unlink(missing_ok=True)
                except OSError:
                    self._logger.debug("Could not remove temporary Canvas file")
