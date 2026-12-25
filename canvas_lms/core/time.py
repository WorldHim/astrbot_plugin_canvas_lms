"""Time parsing, localized display, and relative remaining durations."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, tzinfo

from ..i18n import translate


def parse_datetime(date: str | None) -> datetime | None:
    if not date:
        return None
    try:
        parsed = datetime.fromisoformat(date)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def format_datetime(date: datetime | None, tz: tzinfo, language: str = "zh-CN") -> str:
    if date is None:
        return translate(language, "common.unknown")
    return date.astimezone(tz).strftime("%Y-%m-%d %H:%M")


@dataclass(frozen=True, slots=True)
class Remaining:
    kind: str
    days: int = 0
    hours: int = 0
    minutes: int = 0


def remaining_time(date: datetime | None, now: datetime | None = None) -> Remaining:
    if date is None:
        return Remaining("none")
    now = now or datetime.now(UTC)
    minutes = int((date - now).total_seconds()) // 60
    if minutes <= 0:
        return Remaining("expired")
    days, rest = divmod(minutes, 24 * 60)
    hours, mins = divmod(rest, 60)
    if days:
        return Remaining("days", days=days, hours=hours)
    if hours:
        return Remaining("hours", hours=hours, minutes=mins)
    return Remaining("minutes", minutes=mins)


def format_remaining_time(
    date: datetime | None,
    language: str = "zh-CN",
    now: datetime | None = None,
) -> str:
    remaining = remaining_time(date, now)
    if remaining.kind == "none":
        return translate(language, "time.none")
    if remaining.kind == "expired":
        return translate(language, "time.expired")
    return translate(
        language,
        f"time.{remaining.kind}",
        days=remaining.days,
        hours=remaining.hours,
        minutes=remaining.minutes,
    )
