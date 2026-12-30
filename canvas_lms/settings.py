"""Validation of AstrBot plugin configuration into immutable domain settings."""

from __future__ import annotations

import itertools
import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, tzinfo
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .errors import CanvasConfigError
from .i18n import DEFAULT_LANGUAGE, normalize_language

logger = logging.getLogger(__name__)

DEFAULT_REMIND_HOURS = (24, 12, 6, 3, 0)
DEFAULT_REMIND_GRACE_DAYS = 90
DEFAULT_POLL_INTERVAL_MINUTES = 5


def _invalid(key: str, **params: object) -> CanvasConfigError:
    return CanvasConfigError(key, **params)


def _parse_int(value: object, key: str, minimum: int | None = None) -> int:
    if isinstance(value, bool):
        raise _invalid(key)
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError):
        raise _invalid(key) from None
    if minimum is not None and parsed < minimum:
        raise _invalid(key)
    return parsed


def _parse_remind_hours(value: object) -> tuple[int, ...]:
    if value is None:
        return DEFAULT_REMIND_HOURS
    if isinstance(value, str):
        raw_items: list[object] = value.replace(",", " ").split()
    elif isinstance(value, (list, tuple)):
        raw_items = list(value)
    else:
        raise _invalid("error.config.remind_hours_invalid")

    hours: list[int] = []
    for item in raw_items:
        if isinstance(item, bool):
            raise _invalid("error.config.remind_hours_invalid")
        if isinstance(item, int):
            hours.append(item)
        elif isinstance(item, str) and item.strip():
            try:
                hours.append(int(item.strip()))
            except ValueError:
                raise _invalid("error.config.remind_hours_invalid") from None
        else:
            raise _invalid("error.config.remind_hours_invalid")
    if not hours:
        raise _invalid("error.config.remind_hours_empty")
    if any(hour < 0 for hour in hours):
        raise _invalid("error.config.remind_hours_negative")
    if any(left <= right for left, right in itertools.pairwise(hours)):
        raise _invalid("error.config.remind_hours_order")
    return tuple(hours)


def _parse_push_targets(value: object) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        raise _invalid("error.config.target_invalid")
    targets: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise _invalid("error.config.target_invalid")
        target = item.strip()
        if target and target not in targets:
            targets.append(target)
    return tuple(targets)


def _parse_id_list(value: object, key: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        raw_items: list[object] = value.replace(",", " ").split()
    elif isinstance(value, (list, tuple)):
        raw_items = list(value)
    else:
        raise _invalid(key)
    items: list[str] = []
    for item in raw_items:
        if not isinstance(item, str):
            raise _invalid(key)
        normalized = item.strip()
        if normalized and normalized not in items:
            items.append(normalized)
    return tuple(items)


def _resolve_timezone(value: object) -> tzinfo:
    name = str(value or "").strip()
    if name:
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            logger.warning("Invalid AstrBot timezone %r; using the host timezone", name)
    return _local_timezone()


@dataclass(frozen=True, slots=True)
class Settings:
    base_url: str
    token: str = field(repr=False)
    timezone: tzinfo
    poll_interval_minutes: int
    remind_hours: tuple[int, ...]
    remind_grace_days: int
    language: str
    push_targets: tuple[str, ...]
    allow_users: tuple[str, ...]
    allow_sessions: tuple[str, ...]

    def is_source_allowed(self, user_id: str, umo: str) -> bool:
        if not self.allow_users and not self.allow_sessions:
            return False
        sender = str(user_id or "").strip()
        origin = str(umo or "").strip()
        return (bool(sender) and sender in self.allow_users) or (
            bool(origin) and origin in self.allow_sessions
        )


def load_settings(config: Mapping[str, object], *, astrbot_timezone: object = None) -> Settings:
    """Validate a live AstrBot config mapping.

    Time display uses AstrBot's global ``timezone`` value supplied by the
    caller. The plugin's own config has no timezone setting.

    Raises:
        CanvasConfigError: A missing or invalid setting. Its ``key`` is a
            translation key understood by the runtime catalog.
    """
    raw_url = str(config.get("canvas_base_url", "") or "").strip()
    if not raw_url:
        raise _invalid("error.config.base_url_required")
    try:
        parts = urlsplit(raw_url)
        hostname = parts.hostname
        _ = parts.port
    except ValueError:
        raise _invalid("error.config.base_url_invalid") from None
    if (
        parts.scheme.lower() not in {"http", "https"}
        or not hostname
        or parts.query
        or parts.fragment
        or parts.username is not None
        or parts.password is not None
    ):
        raise _invalid("error.config.base_url_invalid")
    base_url = raw_url.rstrip("/")

    token = str(config.get("canvas_access_token", "") or "").strip()
    if not token:
        raise _invalid("error.config.token_required")

    interval = _parse_int(
        config.get("canvas_poll_interval_minutes", DEFAULT_POLL_INTERVAL_MINUTES),
        "error.config.poll_interval",
        minimum=1,
    )
    grace_days = _parse_int(
        config.get("canvas_remind_grace_days", DEFAULT_REMIND_GRACE_DAYS),
        "error.config.grace_days",
        minimum=0,
    )
    allow_users = _parse_id_list(
        config.get("canvas_allow_users"), "error.config.allowlist_invalid"
    )
    allow_sessions = _parse_id_list(
        config.get("canvas_allow_sessions"), "error.config.allowlist_invalid"
    )
    return Settings(
        base_url=base_url,
        token=token,
        timezone=_resolve_timezone(astrbot_timezone),
        poll_interval_minutes=interval,
        remind_hours=_parse_remind_hours(config.get("canvas_remind_hours")),
        remind_grace_days=grace_days,
        language=normalize_language(config.get("language", DEFAULT_LANGUAGE)),
        push_targets=_parse_push_targets(config.get("canvas_push_targets")),
        allow_users=allow_users,
        allow_sessions=allow_sessions,
    )


def _local_timezone() -> tzinfo:
    return datetime.now().astimezone().tzinfo or UTC
