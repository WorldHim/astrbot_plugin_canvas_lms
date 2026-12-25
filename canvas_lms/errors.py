"""Error types carrying translation keys instead of framework-specific messages."""

from __future__ import annotations

from .i18n import translate


class CanvasError(Exception):
    """Base error for Canvas configuration and API failures."""

    def __init__(self, key: str = "error.canvas.generic", **params: object) -> None:
        self.key = key
        self.params = params
        super().__init__(key)

    def localized(self, language: object) -> str:
        return translate(language, self.key, **self.params)


class CanvasConfigError(CanvasError):
    """The plugin settings or selected push targets are unusable."""


class CanvasAuthError(CanvasError):
    """Canvas rejected the token or denied access."""


class CanvasUnavailableError(CanvasError):
    """Canvas could not be reached or returned a retriable failure."""


class CanvasTimeoutError(CanvasUnavailableError):
    def __init__(self) -> None:
        super().__init__("error.canvas.timeout")


class CanvasNetworkError(CanvasUnavailableError):
    def __init__(self) -> None:
        super().__init__("error.canvas.network")


class DeliveryError(Exception):
    """A message could not be handed to the selected AstrBot platform."""
