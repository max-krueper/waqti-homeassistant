"""Typed exceptions for the Waqti API client."""

from __future__ import annotations


class WaqtiError(Exception):
    """Base exception for all Waqti API client errors."""


class WaqtiConnectionError(WaqtiError):
    """Raised when the Waqti API cannot be reached or returns a server error."""


class WaqtiRateLimitError(WaqtiError):
    """Raised when the Waqti API responds with HTTP 429."""

    def __init__(self, message: str, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class WaqtiNotFoundError(WaqtiError):
    """Raised when a requested mosque or resource does not exist (HTTP 404)."""


class WaqtiValidationError(WaqtiError):
    """Raised when the API rejects request parameters or returns malformed JSON."""
