from __future__ import annotations

from typing import Any

from ..core.utils import get_field
from ..i18n import translate


def course_title(course: Any) -> str:
    code = str(get_field(course, "course_code", "") or "").strip()
    name = str(get_field(course, "name", "") or "").strip()
    return " ".join(part for part in (code, name) if part) or translate("zh-CN", "common.unknown")


def render_course_summary(course: Any, language: str) -> str:
    code = str(get_field(course, "course_code", "") or "").strip()
    name = str(get_field(course, "name", "") or "").strip()
    title = " ".join(part for part in (code, name) if part) or translate(language, "common.unknown")
    url = str(get_field(course, "html_url", "") or "").strip()
    return f"{title}\n{url}" if url else title


def render_course_list_item(course: Any, index: int, language: str) -> str:
    course_id = get_field(course, "id", "")
    return f"{index}. [ID {course_id}] {render_course_summary(course, language)}"


def render_course_detail(course: Any, language: str) -> str:
    name = str(get_field(course, "name", "") or "").strip() or translate(language, "common.unknown")
    course_id = get_field(course, "id", "")
    code = str(get_field(course, "course_code", "") or "").strip() or translate(
        language, "common.not_provided"
    )
    term_obj = get_field(course, "term")
    if isinstance(term_obj, dict):
        term = str(term_obj.get("name") or "").strip()
    else:
        term = str(get_field(term_obj, "name", "") or "").strip() if term_obj else ""
    term = term or translate(language, "common.not_provided")
    teachers_obj = get_field(course, "teachers")
    if isinstance(teachers_obj, list):
        teachers = [
            str(get_field(teacher, "display_name", "") or "").strip() for teacher in teachers_obj
        ]
        teachers_text = ", ".join(item for item in teachers if item)
    else:
        teachers_text = ""
    teachers_text = teachers_text or translate(language, "common.not_provided")
    url = str(get_field(course, "html_url", "") or "").strip()
    lines = [
        f"📚 {name}",
        translate(language, "course.id", id=course_id),
        translate(language, "course.code", code=code),
        translate(language, "course.term", term=term),
        translate(language, "course.teachers", teachers=teachers_text),
    ]
    if url:
        lines.append(translate(language, "course.url", url=url))
    return "\n".join(lines)


def render_course_for_event(course: Any, language: str) -> str:
    return render_course_summary(course, language)
