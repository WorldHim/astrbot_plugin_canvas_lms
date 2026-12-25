"""Small data structures shared by commands, polling, and delivery."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ActionRows = tuple[tuple["ButtonSpec", ...], ...]


@dataclass(frozen=True, slots=True)
class ButtonSpec:
    """A button that invokes either command navigation or an attachment action."""

    label: str
    action: str
    data: dict[str, Any] = field(default_factory=dict)
    style: str = "primary"


@dataclass(frozen=True, slots=True)
class BodyContent:
    """Sanitized Canvas body HTML plus the URL used to resolve relative images."""

    html: str
    base_url: str


@dataclass(frozen=True, slots=True)
class Response:
    """A portable outgoing message before it is converted to a message chain."""

    text: str
    action_rows: ActionRows = ()
    body: BodyContent | None = None


@dataclass(frozen=True, slots=True)
class FileLink:
    name: str
    url: str


@dataclass(frozen=True, slots=True)
class DownloadedFile:
    file_id: int
    name: str
    path: Path
    url: str = ""


@dataclass(frozen=True, slots=True)
class AttachmentOutcome:
    """Files ready to upload plus links for anything that must use a fallback."""

    files: tuple[DownloadedFile, ...] = ()
    fallback: tuple[FileLink, ...] = ()
    notice: str | None = None


@dataclass(frozen=True, slots=True)
class TargetResolution:
    targets: tuple[str, ...]
