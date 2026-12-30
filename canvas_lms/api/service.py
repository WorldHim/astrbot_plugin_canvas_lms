"""Async Canvas API facade.

canvasapi is synchronous, so every network call runs in a worker thread with a
timeout.  Client instances are cached per base URL and token digest, never as a
single process-global Canvas object.
"""

from __future__ import annotations

import asyncio
import hashlib
import html
import logging
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import Any, TypeVar
from urllib.parse import urlsplit

import requests
from canvasapi import Canvas
from canvasapi.assignment import Assignment
from canvasapi.discussion_topic import DiscussionTopic
from canvasapi.exceptions import (
    CanvasException,
    Forbidden,
    InvalidAccessToken,
    Unauthorized,
)

from ..core.file import TreeNode, build_file_tree
from ..errors import (
    CanvasAuthError,
    CanvasError,
    CanvasNetworkError,
    CanvasTimeoutError,
)
from ..settings import Settings

T = TypeVar("T")

logger = logging.getLogger(__name__)

REQUEST_TIMEOUT = 15.0
DOWNLOD_TIMEOUT = 30.0
MAX_DIRECT_FILE_SIZE = 50 * 1024 * 1024
MAX_INFLIGHT_WORKERS = 6

_HTML_FILE_REGEX = re.compile(r'href="([^"]*?/files/(\d+)[^"]*)"[^>]*>(.*?)</a>', re.DOTALL)


class AssignmentBucket(str, Enum):
    ALL = "all"
    PAST = "past"
    OVERDUE = "overdue"
    UNDATED = "undated"
    UNGRADED = "ungraded"
    UNSUBMITTED = "unsubmitted"
    UPCOMING = "upcoming"
    FUTURE = "future"


@dataclass(frozen=True, slots=True)
class FileInfo:
    file_id: int
    name: str
    url: str
    size: int | None


def _clean_html_text(text: str) -> str:
    plain = re.sub(r"<[^>]+>", "", html.unescape(text))
    return plain.strip()


def _extract_item_files(obj: Assignment | DiscussionTopic, html_field: str) -> list[FileInfo]:
    files: list[FileInfo] = []
    seen_ids: set[int] = set()

    for item in getattr(obj, "attachments", None) or []:
        if not isinstance(item, dict):
            continue
        raw_id = item.get("id", -1)
        try:
            file_id = int(raw_id)
        except (TypeError, ValueError):
            continue
        if file_id in seen_ids:
            continue
        seen_ids.add(file_id)
        size = item.get("size")
        files.append(
            FileInfo(
                file_id=file_id,
                name=str(item.get("display_name") or item.get("filename") or "attachment"),
                url=str(item.get("url") or ""),
                size=size if isinstance(size, int) else None,
            )
        )

    body = getattr(obj, html_field, None) or ""
    if isinstance(body, str):
        for url, id_text, link_text in _HTML_FILE_REGEX.findall(body):
            file_id = int(id_text)
            if file_id in seen_ids:
                continue
            seen_ids.add(file_id)
            name = _clean_html_text(link_text)
            if not name or name.lower() == "link":
                name = f"file_{file_id}"
            files.append(
                FileInfo(
                    file_id=file_id,
                    name=name,
                    url=html.unescape(url),
                    size=None,
                )
            )
    return files


def extract_assignment_files(assignment: Assignment | dict[str, Any]) -> list[FileInfo]:
    return _extract_item_files(assignment, "description")


def extract_announcement_files(topic: DiscussionTopic | dict[str, Any]) -> list[FileInfo]:
    return _extract_item_files(topic, "message")


class CanvasClients:
    """Client cache keyed by URL and a digest of the token."""

    def __init__(self) -> None:
        self._clients: dict[str, Canvas] = {}

    @staticmethod
    def _key(settings: Settings) -> str:
        digest = hashlib.sha256(settings.token.encode("utf-8")).hexdigest()
        return f"{settings.base_url}\0{digest}"

    def get(self, settings: Settings) -> Canvas:
        key = self._key(settings)
        client = self._clients.get(key)
        if client is None:
            client = Canvas(settings.base_url, settings.token)
            self._clients[key] = client
        return client


def _origin(url: str) -> tuple[str, str, int | None] | None:
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    if port is None:
        port = {"http": 80, "https": 443}.get(parts.scheme.lower())
    return (parts.scheme.lower(), (parts.hostname or "").lower(), port)


def _response_header(response: Any, name: str) -> str | None:
    headers = getattr(response, "headers", None)
    if headers is None:
        return None
    try:
        items = headers.items()
    except AttributeError:
        return None
    for key, value in items:
        if str(key).lower() == name.lower():
            return str(value)
    return None


def _default_stream_get(
    url: str, *, headers: dict[str, str], stream: bool = True, timeout: float = DOWNLOD_TIMEOUT
) -> Any:
    return requests.get(url, headers=headers, stream=stream, timeout=timeout)


class CanvasAPI:
    """All Canvas reads needed by commands and polling."""

    def __init__(
        self,
        clients: CanvasClients | None = None,
        *,
        stream_get: Callable[..., Any] | None = None,
        download_timeouts: float = DOWNLOD_TIMEOUT,
    ) -> None:
        self.clients = clients or CanvasClients()
        self._stream_get = stream_get or _default_stream_get
        self._download_timeouts = download_timeouts
        self._worker_lock = threading.Lock()
        self._active_workers = 0

    def _take_worker(self) -> bool:
        with self._worker_lock:
            if self._active_workers >= MAX_INFLIGHT_WORKERS:
                return False
            self._active_workers += 1
            return True

    def _release_worker(self) -> None:
        with self._worker_lock:
            if self._active_workers > 0:
                self._active_workers -= 1

    async def _call(
        self,
        settings: Settings,
        operation: Callable[[Canvas], T],
        timeout: float = REQUEST_TIMEOUT,
    ) -> T:
        canvas = self.clients.get(settings)
        if not self._take_worker():
            raise CanvasTimeoutError()

        def run() -> T:
            try:
                return operation(canvas)
            finally:
                self._release_worker()

        try:
            return await asyncio.wait_for(
                asyncio.to_thread(run),
                timeout=timeout,
            )
        except TimeoutError:
            raise CanvasTimeoutError() from None
        except CanvasTimeoutError:
            raise
        except (InvalidAccessToken, Unauthorized):
            raise CanvasAuthError("error.canvas.auth_invalid") from None
        except Forbidden:
            raise CanvasAuthError("error.canvas.forbidden") from None
        except CanvasException:
            raise CanvasError("error.canvas.generic") from None
        except OSError:
            raise CanvasNetworkError() from None

    async def get_current_user(self, settings: Settings) -> Any:
        return await self._call(settings, lambda canvas: canvas.get_current_user())

    async def list_courses(self, settings: Settings) -> list[Any]:
        return await self._call(
            settings,
            lambda canvas: list(
                canvas.get_courses(include=["html_url"], enrollment_state="active")
            ),
        )

    async def get_course(self, settings: Settings, course_id: int) -> Any:
        return await self._call(
            settings,
            lambda canvas: canvas.get_course(course_id, include=["html_url", "term", "teachers"]),
        )

    async def list_assignments(
        self,
        settings: Settings,
        course_id: int,
        bucket: AssignmentBucket = AssignmentBucket.ALL,
        *,
        course: Any | None = None,
    ) -> list[Any]:
        if course is None:
            course = await self._call(settings, lambda canvas: canvas.get_course(course_id))
        kwargs: dict[str, object] = {"include": ["submission"]}
        if bucket is not AssignmentBucket.ALL:
            kwargs["bucket"] = bucket.value
        return await self._call(
            settings,
            lambda _canvas: list(course.get_assignments(**kwargs)),
        )

    async def get_assignment(
        self,
        settings: Settings,
        course_id: int,
        assignment_id: int,
        *,
        course: Any | None = None,
    ) -> Any:
        if course is None:
            course = await self._call(settings, lambda canvas: canvas.get_course(course_id))
        return await self._call(
            settings,
            lambda _canvas: course.get_assignment(
                assignment_id,
                include=["submission"],
                all_dates=True,
            ),
        )

    async def list_announcements(
        self, settings: Settings, course_id: int, *, course: Any | None = None
    ) -> list[Any]:
        if course is None:
            course = await self._call(settings, lambda canvas: canvas.get_course(course_id))
        return await self._call(
            settings,
            lambda _canvas: list(course.get_discussion_topics(only_announcements=True)),
        )

    async def get_announcement(
        self,
        settings: Settings,
        course_id: int,
        topic_id: int,
        *,
        course: Any | None = None,
    ) -> Any | None:
        if course is None:
            course = await self._call(settings, lambda canvas: canvas.get_course(course_id))
        topic = await self._call(
            settings,
            lambda _canvas: course.get_discussion_topic(topic_id),
        )
        if not getattr(topic, "is_announcement", False):
            return None
        return topic

    async def list_todo(self, settings: Settings) -> list[Any]:
        return await self._call(settings, lambda canvas: list(canvas.get_todo_items()))

    async def get_course_files(
        self, settings: Settings, course_id: int, *, course: Any | None = None
    ) -> list[TreeNode]:
        if course is None:
            course = await self._call(settings, lambda canvas: canvas.get_course(course_id))
        folders = await self._call(settings, lambda _canvas: list(course.get_folders()))
        files = await self._call(settings, lambda _canvas: list(course.get_files()))
        return build_file_tree(folders, files)

    async def get_assignment_files(
        self,
        settings: Settings,
        course_id: int,
        assignment_id: int,
        *,
        course: Any | None = None,
    ) -> list[FileInfo]:
        if course is None:
            course = await self._call(settings, lambda canvas: canvas.get_course(course_id))
        assignment = await self._call(
            settings,
            lambda _canvas: course.get_assignment(assignment_id),
        )
        return extract_assignment_files(assignment)

    async def get_announcement_files(
        self,
        settings: Settings,
        course_id: int,
        topic_id: int,
        *,
        course: Any | None = None,
    ) -> list[FileInfo]:
        if course is None:
            course = await self._call(settings, lambda canvas: canvas.get_course(course_id))
        topic = await self._call(
            settings,
            lambda _canvas: course.get_discussion_topic(topic_id),
        )
        return extract_announcement_files(topic)

    def _stream_file_bytes(
        self, settings: Settings, url: str, max_bytes: int, timeout: float
    ) -> bytes | None:
        headers = {"User-Agent": "astrbot-canvas-lms"}
        if _origin(url) is not None and _origin(url) == _origin(settings.base_url):
            headers["Authorization"] = f"Bearer {settings.token}"
        response = self._stream_get(
            url, headers=headers, stream=True, timeout=timeout
        )
        try:
            status = getattr(response, "status_code", 200)
            if status in (401, 403):
                raise CanvasAuthError("error.canvas.auth_invalid")
            if not isinstance(status, int) or status < 200 or status >= 300:
                raise CanvasNetworkError()
            content_length = _response_header(response, "Content-Length")
            if content_length is not None:
                try:
                    if int(content_length) > max_bytes:
                        return None
                except ValueError:
                    pass
            chunks: list[bytes] = []
            total = 0
            for chunk in response.iter_content(64 * 1024):
                if isinstance(chunk, str):
                    chunk = chunk.encode("utf-8")
                if not isinstance(chunk, (bytes, bytearray)):
                    return None
                raw = bytes(chunk)
                chunks.append(raw)
                total += len(raw)
                if total > max_bytes:
                    return None
            return b"".join(chunks)
        finally:
            try:
                response.close()
            except Exception:
                logger.debug("Could not close Canvas download response")

    async def download_file_bytes(
        self,
        settings: Settings,
        file_id: int,
        max_bytes: int = MAX_DIRECT_FILE_SIZE,
    ) -> tuple[Any, bytes | None]:
        file_obj = await self._call(settings, lambda canvas: canvas.get_file(file_id))
        size = getattr(file_obj, "size", None)
        if isinstance(size, int) and size > max_bytes:
            return file_obj, None
        url = str(getattr(file_obj, "url", "") or "").strip()
        if not url:
            return file_obj, None
        if not self._take_worker():
            raise CanvasTimeoutError()

        def run() -> bytes | None:
            try:
                return self._stream_file_bytes(
                    settings, url, max_bytes, self._download_timeouts
                )
            finally:
                self._release_worker()

        try:
            payload = await asyncio.wait_for(
                asyncio.to_thread(run),
                timeout=self._download_timeouts,
            )
        except CanvasError:
            raise
        except TimeoutError:
            raise CanvasTimeoutError() from None
        except OSError:
            raise CanvasNetworkError() from None
        except Exception:
            raise CanvasNetworkError() from None
        if not isinstance(payload, (bytes, bytearray)):
            return file_obj, None
        if len(payload) > max_bytes:
            return file_obj, None
        return file_obj, bytes(payload)
