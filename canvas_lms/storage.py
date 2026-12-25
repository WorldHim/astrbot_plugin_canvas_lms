"""Atomic JSON storage for the single Canvas polling baseline."""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar

T = TypeVar("T")


def default_state() -> dict[str, Any]:
    return {
        "initialized": False,
        "last_poll_at": None,
        "last_error": None,
        "courses": {},
        "assignments": {},
        "announcements": {},
        "files": {},
    }


def _normalize_state(data: object) -> dict[str, Any]:
    state = default_state()
    if not isinstance(data, dict):
        return state
    state["initialized"] = data.get("initialized") is True
    state["last_poll_at"] = data.get("last_poll_at")
    state["last_error"] = data.get("last_error")
    for key in ("courses", "assignments", "announcements", "files"):
        if isinstance(data.get(key), dict):
            state[key] = data[key]
    return state


class StateStore:
    """A single-file store whose updates are serialized and atomically replaced."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = asyncio.Lock()

    def load(self) -> dict[str, Any]:
        try:
            raw = self.path.read_text(encoding="utf-8")
            return _normalize_state(json.loads(raw))
        except (OSError, ValueError, TypeError):
            return default_state()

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
