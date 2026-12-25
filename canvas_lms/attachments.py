"""Attachment discovery, authenticated download, and safe temporary filenames."""

from __future__ import annotations

import uuid
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from .api.service import (
    MAX_DIRECT_FILE_SIZE,
    CanvasAPI,
    FileInfo,
)
from .core.file import sanitize_filename
from .errors import CanvasError
from .i18n import translate
from .models import AttachmentOutcome, DownloadedFile, FileLink
from .settings import Settings


def build_file_link(base_url: str, course_id: str, item: FileInfo) -> FileLink:
    raw = (item.url or "").strip()
    root = base_url.rstrip("/") + "/"
    if raw:
        parsed = urlsplit(raw)
        if parsed.scheme.lower() in {"http", "https"} and parsed.netloc:
            url = raw
        elif not parsed.scheme and not parsed.netloc:
            url = urljoin(root, raw)
        else:
            url = ""
    else:
        url = ""
    if not url:
        url = f"{root}courses/{course_id}/files/{item.file_id}"
    return FileLink(name=item.name, url=url)


async def collect_attachments(
    *,
    api: CanvasAPI,
    settings: Settings,
    course_id: int,
    kind: str,
    item_id: int,
    temp_dir: Path,
) -> AttachmentOutcome:
    """List and download all attachments, converting per-file failures to links."""
    if kind == "assignment":
        items = await api.get_assignment_files(settings, course_id, item_id)
    else:
        items = await api.get_announcement_files(settings, course_id, item_id)
    if not items:
        return AttachmentOutcome(notice=translate(settings.language, "attachments.none"))

    downloaded: list[DownloadedFile] = []
    fallback: list[FileLink] = []
    temp_dir = Path(temp_dir)
    temp_dir.mkdir(parents=True, exist_ok=True)
    for item in items:
        try:
            file_obj, data = await api.download_file_bytes(
                settings, item.file_id, max_bytes=MAX_DIRECT_FILE_SIZE
            )
        except CanvasError:
            fallback.append(build_file_link(settings.base_url, str(course_id), item))
            continue
        if data is None:
            fallback.append(build_file_link(settings.base_url, str(course_id), item))
            continue
        original_name = str(
            getattr(file_obj, "display_name", None)
            or getattr(file_obj, "filename", None)
            or item.name
            or f"file_{item.file_id}"
        )
        display_name = sanitize_filename(original_name)[:160]
        # The displayed name is preserved separately. Keeping the on-disk name
        # short avoids Windows path-length failures for long Canvas filenames.
        suffix = Path(display_name).suffix[:20]
        path = temp_dir / f"{uuid.uuid4().hex}{suffix}"
        try:
            path.write_bytes(data)
        except OSError:
            fallback.append(build_file_link(settings.base_url, str(course_id), item))
            continue
        downloaded.append(
            DownloadedFile(
                file_id=item.file_id,
                name=display_name,
                path=path,
                url=build_file_link(settings.base_url, str(course_id), item).url,
            )
        )
    return AttachmentOutcome(files=tuple(downloaded), fallback=tuple(fallback))
