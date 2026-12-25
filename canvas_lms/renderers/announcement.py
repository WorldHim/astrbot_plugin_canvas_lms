from __future__ import annotations

from typing import Any

from ..core.utils import get_field
from ..i18n import translate


def announcement_title(announcement: Any, language: str) -> str:
    title = str(get_field(announcement, "title", "") or "").strip() or translate(
        language, "common.unknown"
    )
    if get_field(announcement, "read_state") != "read":
        return f"{translate(language, 'announcement.unread_prefix')}{title}"
    return title


def render_announcement_summary(announcement: Any, language: str) -> str:
    title = announcement_title(announcement, language)
    url = str(get_field(announcement, "html_url", "") or "").strip()
    return f"{title}\n{url}" if url else title


def render_announcement_list_item(announcement: Any, index: int, language: str) -> str:
    announcement_id = get_field(announcement, "id", "")
    return f"{index}. [ID {announcement_id}] {render_announcement_summary(announcement, language)}"


def render_announcement_detail(announcement: Any, language: str) -> str:
    title = announcement_title(announcement, language)
    announcement_id = get_field(announcement, "id", "")
    url = str(get_field(announcement, "html_url", "") or "").strip()
    lines = [
        f"📢 {title}",
        translate(language, "announcement.id", id=announcement_id),
    ]
    if url:
        lines.append(translate(language, "course.url", url=url))
    return "\n".join(lines)
