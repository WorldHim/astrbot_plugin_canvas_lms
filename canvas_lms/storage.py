"""Atomic JSON storage for the single Canvas polling baseline."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import tempfile
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar

T = TypeVar("T")
STATE_SCHEMA_VERSION = 1

logger = logging.getLogger(__name__)


class StateCorruptionError(Exception):
    """The state file is readable text but its structure cannot be trusted."""


def default_state() -> dict[str, Any]:
    return {
        "schema_version": STATE_SCHEMA_VERSION,
        "initialized": False,
        "last_poll_at": None,
        "last_error": None,
        "courses": {},
        "assignments": {},
        "announcements": {},
        "files": {},
    }


def _validate_item_map(value: object, *, assignments: bool = False) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise StateCorruptionError()
    for course_id, items in value.items():
        if not isinstance(course_id, str) or not isinstance(items, dict):
            raise StateCorruptionError()
        for item_id, item in items.items():
            if not isinstance(item_id, str) or not isinstance(item, dict):
                raise StateCorruptionError()
            if assignments and "if_reminded" in item:
                flags = item["if_reminded"]
                if not isinstance(flags, list) or not all(
                    isinstance(flag, bool) for flag in flags
                ):
                    raise StateCorruptionError()
    return value


def _normalize_state(data: object) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise StateCorruptionError()
    version = data.get("schema_version")
    if version is not None and (
        isinstance(version, bool)
        or not isinstance(version, int)
        or version != STATE_SCHEMA_VERSION
    ):
        raise StateCorruptionError()
    state = default_state()
    state["initialized"] = data.get("initialized") is True
    state["last_poll_at"] = data.get("last_poll_at")
    state["last_error"] = data.get("last_error")
    courses = data.get("courses", {})
    if not isinstance(courses, dict):
        raise StateCorruptionError()
    for course_id, course in courses.items():
        if not isinstance(course_id, str) or not isinstance(course, dict):
            raise StateCorruptionError()
    state["courses"] = courses
    for key in ("assignments", "announcements"):
        state[key] = _validate_item_map(
            data.get(key, {}), assignments=key == "assignments"
        )
    files = data.get("files", {})
    if not isinstance(files, dict):
        raise StateCorruptionError()
    state["files"] = files
    return state


class StateStore:
    """A single-file store whose updates are serialized and atomically replaced."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = asyncio.Lock()

    def load(self) -> dict[str, Any]:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except OSError:
            return default_state()
        try:
            return _normalize_state(json.loads(raw))
        except (StateCorruptionError, ValueError, TypeError):
            self._quarantine()
            return default_state()

    def _quarantine(self) -> None:
        if not self.path.exists():
            return
        try:
            backup = self.path.parent / (
                f"{self.path.name}.corrupt-{int(time.time())}-{uuid.uuid4().hex[:8]}.bak"
            )
            os.replace(self.path, backup)
            logger.warning("Corrupt Canvas state moved to %s", backup.name)
        except (OSError, ValueError):
            logger.warning("Could not quarantine corrupt Canvas state")

    def save(self, state: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(state, ensure_ascii=False, indent=2)
        fd, temp_name = tempfile.mkstemp(
            dir=self.path.parent, prefix=f".{self.path.name}.", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_name, self.path)
        except BaseException:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
            raise

    async def update(self, action: Callable[[dict[str, Any]], T]) -> T:
        async with self._lock:
            state = self.load()
            result = action(state)
            self.save(state)
            return result
