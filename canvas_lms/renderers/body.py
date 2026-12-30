"""Sanitizing and self-contained preparation of Canvas body HTML for t2i."""

from __future__ import annotations

import base64
import html
import re
from collections.abc import Awaitable, Callable
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

MAX_HTML_CHARS = 20_000
MAX_SOURCE_BYTES = 10 * 1024 * 1024
MAX_TOTAL_INLINE_BYTES = 20 * 1024 * 1024
MAX_INLINE_IMAGES = 20

_FILE_ID = re.compile(r"/files/(\d+)(?:/|$)")
_IMG_SRC = re.compile(
    r"""(<img\b[^>]*?)\bsrc\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", re.IGNORECASE
)

_ALLOWED_TAGS = frozenset(
    {
        "a",
        "article",
        "aside",
        "b",
        "blockquote",
        "br",
        "caption",
        "code",
        "col",
        "colgroup",
        "dd",
        "del",
        "details",
        "div",
        "dl",
        "dt",
        "em",
        "figcaption",
        "figure",
        "footer",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "header",
        "hr",
        "i",
        "img",
        "ins",
        "li",
        "main",
        "ol",
        "p",
        "pre",
        "s",
        "section",
        "span",
        "strong",
        "sub",
        "summary",
        "sup",
        "table",
        "tbody",
        "td",
        "tfoot",
        "th",
        "thead",
        "tr",
        "u",
        "ul",
    }
)
_VOID_TAGS = frozenset({"br", "col", "hr", "img"})
_BLOCKED_CONTENT_TAGS = frozenset(
    {
        "applet",
        "audio",
        "canvas",
        "embed",
        "form",
        "frame",
        "frameset",
        "iframe",
        "math",
        "noembed",
        "noframes",
        "noscript",
        "object",
        "plaintext",
        "script",
        "select",
        "style",
        "svg",
        "template",
        "textarea",
        "title",
        "video",
        "xmp",
    }
)
_ALLOWED_ATTRS = {
    "a": frozenset({"href", "title"}),
    "img": frozenset({"src", "alt", "title", "width", "height"}),
    "td": frozenset({"colspan", "rowspan"}),
    "th": frozenset({"colspan", "rowspan", "scope"}),
    "ol": frozenset({"start"}),
    "li": frozenset({"value"}),
    "details": frozenset({"open"}),
}
_SAFE_DATA_IMAGE = re.compile(
    r"^data:image/(?:png|jpeg|gif|webp);base64,[a-z0-9+/=\s]+$", re.IGNORECASE
)
_DIMENSION = re.compile(r"^(?:\d{1,4}%?|\d{1,4})$")
_INTEGER_ATTR = re.compile(r"^-?\d{1,6}$")

_STYLE = """
body {
  margin: 0;
  padding: 12px;
  font-family: "Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC",
    "Source Han Sans SC", "WenQuanYi Micro Hei", sans-serif;
  font-size: 14px;
  line-height: 1.6;
  color: #1f2328;
  word-break: break-word;
  background: #ffffff;
}
img { max-width: 100%; height: auto; }
table { border-collapse: collapse; max-width: 100%; }
td, th { border: 1px solid #d0d7de; padding: 4px 6px; }
pre { white-space: pre-wrap; word-break: break-all; }
a { color: #0969da; }
"""

# A static template keeps Canvas HTML out of Jinja source parsing.
RENDER_TEMPLATE = (
    '<!DOCTYPE html><html><head><meta charset="utf-8"><style>'
    + _STYLE
    + "</style></head><body>{{ canvas_html | safe }}</body></html>"
)


def _safe_href(value: str) -> str | None:
    cleaned = "".join(character for character in value if ord(character) >= 32).strip()
    lowered = cleaned.lower()
    if lowered.startswith(("https://", "http://", "mailto:")):
        return cleaned
    return None


class _CanvasBodySanitizer(HTMLParser):
    """Serialize only known passive tags and safe attributes.

    Active elements and their contents are dropped rather than merely
    unwrapped: rendering untrusted Canvas bodies happens in a real browser.
    Unknown wrapper elements are discarded while their text children survive.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.blocked_depth = 0
        self.has_visible_text = False
        self.has_image = False
        self.output_length = 0
        self.truncated = False

    def _append_complete(self, text: str) -> bool:
        if self.truncated:
            return False
        if len(text) > MAX_HTML_CHARS - self.output_length:
            self.truncated = True
            return False
        self.parts.append(text)
        self.output_length += len(text)
        return True

    def _append_data(self, text: str) -> str:
        if self.truncated:
            return ""
        remaining = MAX_HTML_CHARS - self.output_length
        if len(text) > remaining:
            text = text[:remaining]
            self.truncated = True
        if text:
            self.parts.append(text)
            self.output_length += len(text)
        return text

    def _emit_start(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in _ALLOWED_TAGS:
            return
        allowed = _ALLOWED_ATTRS.get(tag, frozenset())
        rendered: list[str] = []
        seen: set[str] = set()
        has_src = False
        for name, value in attrs:
            name = name.lower()
            if name in seen or name not in allowed:
                continue
            seen.add(name)
            if value is None:
                if name == "open":
                    rendered.append(" open")
                continue
            if name == "href":
                safe = _safe_href(value)
                if safe is None:
                    continue
                value = safe
            elif name == "src":
                value = value.strip()
                if not value:
                    continue
                has_src = True
            elif name in {"width", "height"}:
                if not _DIMENSION.fullmatch(value.strip()):
                    continue
                value = value.strip()
            elif name in {"colspan", "rowspan", "start", "value"}:
                if not _INTEGER_ATTR.fullmatch(value.strip()):
                    continue
                value = value.strip()
            elif name == "scope":
                if value.lower() not in {"row", "col", "rowgroup", "colgroup"}:
                    continue
                value = value.lower()
            else:
                value = value[:1000]
            rendered.append(f' {name}="{html.escape(value, quote=True)}"')
        suffix = "".join(rendered)
        emitted = self._append_complete(f"<{tag}{suffix}>")
        if emitted and tag == "img" and has_src:
            self.has_image = True

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if self.blocked_depth:
            if tag in _BLOCKED_CONTENT_TAGS:
                self.blocked_depth += 1
            return
        if tag in _BLOCKED_CONTENT_TAGS:
            self.blocked_depth = 1
            return
        self._emit_start(tag, attrs)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if self.blocked_depth or tag in _BLOCKED_CONTENT_TAGS:
            return
        self._emit_start(tag, attrs)
        if tag not in _VOID_TAGS and tag in _ALLOWED_TAGS:
            self._append_complete(f"</{tag}>")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in _BLOCKED_CONTENT_TAGS:
            if self.blocked_depth:
                self.blocked_depth -= 1
            return
        if self.blocked_depth:
            return
        if tag in _ALLOWED_TAGS and tag not in _VOID_TAGS:
            self._append_complete(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        if self.blocked_depth or not data:
            return
        appended = self._append_data(html.escape(data, quote=False))
        if appended.replace("\xa0", " ").strip():
            self.has_visible_text = True

    def handle_comment(self, data: str) -> None:
        return

    def handle_decl(self, decl: str) -> None:
        return

    def handle_pi(self, data: str) -> None:
        return

    def unknown_decl(self, data: str) -> None:
        return


def prepare_body_html(content: str | None) -> str:
    """Allowlist Canvas body markup, bound its length, and skip empty shells."""
    if not content or not isinstance(content, str):
        return ""
    parser = _CanvasBodySanitizer()
    try:
        # Bound parser input before building an output tree. The final bound is
        # applied again after escaping, which can expand attribute characters.
        parser.feed(content[: MAX_HTML_CHARS * 5])
        parser.close()
    except Exception:
        # HTMLParser is lenient, but malformed input must never break a command.
        return ""
    if not parser.has_visible_text and not parser.has_image:
        return ""
    cleaned = "".join(parser.parts).strip()
    if parser.truncated and len(cleaned) < MAX_HTML_CHARS:
        cleaned += "…"
    return cleaned


def _origin(url: str) -> tuple[str, str, int | None]:
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return ("", "", None)
    if port is None:
        port = {"http": 80, "https": 443}.get(parts.scheme.lower())
    return (parts.scheme.lower(), (parts.hostname or "").lower(), port)


def _mime_for(url: str, data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    suffix = urlsplit(url).path.lower().rsplit(".", 1)[-1]
    return {
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "gif": "image/gif",
        "webp": "image/webp",
    }.get(suffix, "image/png")


async def inline_canvas_images(
    document_html: str,
    *,
    canvas_base_url: str,
    base_url: str,
    fetch_file: Callable[[int, int], Awaitable[bytes | None]],
) -> str:
    """Inline only authenticated Canvas file images; external images are dropped.

    ``fetch_file(file_id, max_bytes)`` is supplied by the caller so this helper
    remains independent of the Canvas client and easy to test.
    """

    canvas_origin = _origin(canvas_base_url.rstrip("/") + "/")
    total_bytes = 0
    inline_count = 0
    cache: dict[int, str | None] = {}

    async def resolve(raw_src: str) -> str | None:
        nonlocal total_bytes, inline_count
        src = html.unescape(raw_src.strip())
        if not src:
            return None
        if _SAFE_DATA_IMAGE.fullmatch(src):
            return src
        absolute = urljoin(base_url, src)
        if _origin(absolute) != canvas_origin:
            return None
        parts = urlsplit(absolute)
        match = _FILE_ID.search(parts.path)
        if match is None:
            return None
        file_id = int(match.group(1))
        if file_id in cache:
            return cache[file_id]
        if inline_count >= MAX_INLINE_IMAGES:
            return None
        remaining = MAX_TOTAL_INLINE_BYTES - total_bytes
        if remaining <= 0:
            cache[file_id] = None
            return None
        data = await fetch_file(file_id, min(MAX_SOURCE_BYTES, remaining))
        if not data:
            cache[file_id] = None
            return None
        total_bytes += len(data)
        inline_count += 1
        encoded = base64.b64encode(data).decode("ascii")
        uri = f"data:{_mime_for(absolute, data)};base64,{encoded}"
        cache[file_id] = uri
        return uri

    matches = list(_IMG_SRC.finditer(document_html))
    if not matches:
        return document_html
    replacements: list[tuple[int, int, str]] = []
    for match in matches:
        raw = (
            match.group(2)
            if match.group(2) is not None
            else (match.group(3) if match.group(3) is not None else match.group(4))
        )
        uri = await resolve(raw or "")
        if uri is None:
            # Remove the attribute rather than leaving an external URL for the renderer.
            replacements.append((match.start(), match.end(), match.group(1)))
        else:
            replacements.append((match.start(), match.end(), f'{match.group(1)}src="{uri}"'))
    result = document_html
    for start, end, value in reversed(replacements):
        result = result[:start] + value + result[end:]
    return result
