"""AstrBot 4.30 entry point for the Canvas LMS assistant."""

from __future__ import annotations

import asyncio
import contextlib
import time
from pathlib import Path
from typing import Any

from astrbot.api import AstrBotConfig
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star
from astrbot.api.util import get_astrbot_data_path

from .canvas_lms.api.service import CanvasAPI
from .canvas_lms.astrbot_adapter import (
    AstrBotBodyRenderer,
    AstrBotMessenger,
    AstrBotTargetResolver,
)
from .canvas_lms.commands import (
    CanvasCommandService,
    ParsedCommand,
    parse_attachment_data,
    parse_nav_data,
)
from .canvas_lms.i18n import normalize_language, translate
from .canvas_lms.models import AttachmentOutcome, Response
from .canvas_lms.poll.runner import PollRunner, PollStatus
from .canvas_lms.settings import load_settings
from .canvas_lms.storage import StateStore

PLUGIN_NAME = "astrbot_plugin_canvas_lms"
DEFAULT_POLL_SECONDS = 300
TEMP_FILE_MAX_AGE_SECONDS = 24 * 60 * 60
MAX_BACKOFF_FACTOR = 16
POLL_LOG_EVERY_FAILURES = 5


def poll_backoff_seconds(base_seconds: int, failure_count: int) -> int:
    exp = min(max(failure_count, 0), 4)
    return base_seconds * (2 ** exp)


class CanvasLMSPlugin(Star):
    """Single-account Canvas LMS commands and config-driven QQ private pushes."""

    def __init__(self, context: Context, config: AstrBotConfig | dict[str, Any]) -> None:
        super().__init__(context, config)
        self.config = config
        self._data_dir = Path(get_astrbot_data_path()) / "plugin_data" / PLUGIN_NAME
        self._temp_dir = self._data_dir / "tmp"
        self._store = StateStore(self._data_dir / "state.json")
        self._api = CanvasAPI()

        def settings_provider():
            astrbot_timezone = self.context.get_config().get("timezone")
            return load_settings(self.config, astrbot_timezone=astrbot_timezone)

        def language_provider() -> str:
            return normalize_language(self.config.get("language"))

        self._settings_provider = settings_provider
        self._language_provider = language_provider
        self._body_renderer = AstrBotBodyRenderer(self.html_render, self._api, self.logger)
        self._messenger = AstrBotMessenger(
            context=context,
            settings_provider=settings_provider,
            language_provider=language_provider,
            body_renderer=self._body_renderer,
            logger=self.logger,
        )
        self._poller = PollRunner(
            settings_provider=settings_provider,
            language_provider=language_provider,
            api=self._api,
            store=self._store,
            target_resolver=AstrBotTargetResolver(context),
            sender=self._messenger,
            logger=self.logger,
        )
        self._service = CanvasCommandService(
            config=self.config,
            settings_provider=settings_provider,
            language_provider=language_provider,
            api=self._api,
            poller=self._poller,
            temp_dir=self._temp_dir,
        )
        self._poll_task: asyncio.Task[None] | None = None
        self._poll_failure_count = 0
        self._last_poll_error: str | None = None

    async def initialize(self) -> None:
        """Start the single poll loop and clean stale attachment temp files."""
        self._cleanup_temp_files()
        if self._poll_task is None or self._poll_task.done():
            self._poll_task = asyncio.create_task(self._poll_loop(), name="canvas-lms-poller")

    async def terminate(self) -> None:
        """Stop and await the poll loop so a reload cannot leave duplicates."""
        task = self._poll_task
        self._poll_task = None
        if task is None:
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    def _cleanup_temp_files(self) -> None:
        if not self._temp_dir.exists():
            return
        cutoff = time.time() - TEMP_FILE_MAX_AGE_SECONDS
        for path in self._temp_dir.iterdir():
            try:
                if path.is_file() and path.stat().st_mtime < cutoff:
                    path.unlink(missing_ok=True)
            except OSError:
                continue

    def _poll_interval_seconds(self) -> int:
        try:
            minutes = int(self.config.get("canvas_poll_interval_minutes", 5))
        except (TypeError, ValueError):
            minutes = 5
        return max(1, minutes) * 60

    async def _poll_loop(self) -> None:
        while True:
            await asyncio.sleep(
                poll_backoff_seconds(self._poll_interval_seconds(), self._poll_failure_count)
            )
            try:
                result = await self._poller.run(manual=False)
            except asyncio.CancelledError:
                raise
            except Exception:
                self._record_poll_failure(
                    translate(self._language_provider(), "error.canvas.unknown")
                )
                continue
            self._record_poll_result(result)

    def _record_poll_failure(self, message: str) -> None:
        self._poll_failure_count += 1
        if (
            self._poll_failure_count == 1
            or message != self._last_poll_error
            or self._poll_failure_count % POLL_LOG_EVERY_FAILURES == 0
        ):
            self.logger.warning("Canvas background poll failed: %s", message)
        else:
            self.logger.debug(
                "Canvas background poll still failed (%d): %s",
                self._poll_failure_count,
                message,
            )
        self._last_poll_error = message

    def _record_poll_result(self, result: Any) -> None:
        if result.status is PollStatus.FAILED:
            self._record_poll_failure(
                result.error
                or translate(self._language_provider(), "error.canvas.unknown")
            )
            return
        if self._poll_failure_count:
            self.logger.info(
                "Canvas poll recovered after %d failure(s)", self._poll_failure_count
            )
        self._poll_failure_count = 0
        self._last_poll_error = None
        if result.status is PollStatus.SKIPPED:
            self.logger.debug("Canvas background poll skipped: %s", result.reason)
        elif result.status is PollStatus.NOTIFIED:
            self.logger.info("Canvas background poll sent %d change(s)", len(result.events))

    async def _send_result(self, umo: str, result: Response | AttachmentOutcome) -> bool:
        if isinstance(result, AttachmentOutcome):
            return await self._messenger.send_attachments(umo, result)
        return await self._messenger.send_response(umo, result)

    async def _send_internal_error(self, umo: str) -> None:
        try:
            await self._messenger.send_response(
                umo,
                Response(translate(self._language_provider(), "error.internal")),
            )
        except Exception:
            self.logger.exception("Could not send Canvas error reply")

    def _sender_id(self, event: Any) -> str:
        try:
            return str(event.get_sender_id() or "")
        except Exception:
            return ""

    @filter.command("canvas")
    async def canvas(self, event: AstrMessageEvent) -> None:
        """Canvas LMS 指令入口；发送 /canvas help 查看全部子命令。"""
        try:
            settings = self._settings_provider()
            if not settings.is_source_allowed(
                self._sender_id(event), event.unified_msg_origin
            ):
                await self._messenger.send_response(
                    event.unified_msg_origin,
                    Response(translate(settings.language, "error.access.denied")),
                )
                return
            result = await self._service.run_text(event.message_str)
            await self._send_result(event.unified_msg_origin, result)
        except asyncio.CancelledError:
            raise
        except Exception:
            self.logger.exception("Canvas command failed unexpectedly")
            await self._send_internal_error(event.unified_msg_origin)
        finally:
            event.stop_event()

    @filter.button_action()
    async def canvas_button(self, event: AstrMessageEvent) -> None:
        """处理 Canvas 导航和附件按钮回调。"""
        interaction = event.get_button_interaction()
        if interaction is None:
            return
        action_id = str(interaction.action_id or "")
        if action_id.startswith("canvas_lms:nav:"):
            is_navigation = True
        elif action_id.startswith("canvas_lms:att:"):
            is_navigation = False
        else:
            # Another plugin's portable button; do not consume its event.
            return

        event.stop_event()
        umo = event.unified_msg_origin
        language = self._language_provider()
        try:
            settings = self._settings_provider()
            if not settings.is_source_allowed(self._sender_id(event), umo):
                await self._messenger.send_response(
                    umo,
                    Response(translate(settings.language, "error.access.denied")),
                )
                return
            if is_navigation:
                parsed = parse_nav_data(interaction.data)
                if parsed is None:
                    await self._messenger.send_response(
                        umo,
                        Response(translate(language, "error.action.invalid")),
                    )
                    return
                result: Response | AttachmentOutcome = await self._service.run_navigation(parsed)
            else:
                attachment = parse_attachment_data(interaction.data)
                if attachment is None:
                    await self._messenger.send_response(
                        umo,
                        Response(translate(language, "error.attachments.invalid")),
                    )
                    return
                course_id, kind, item_id = attachment
                result = await self._service.fetch_attachments(
                    ParsedCommand(
                        "attachments",
                        {
                            "course_id": course_id,
                            "kind": kind,
                            "item_id": item_id,
                        },
                    )
                )
            await self._send_result(umo, result)
        except asyncio.CancelledError:
            raise
        except Exception:
            self.logger.exception("Canvas button action failed unexpectedly")
            await self._send_internal_error(umo)
