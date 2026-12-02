"""Errors, one class per kind, so callers can tell them apart and middleware can decide what to retry."""
from typing import Optional


class AisdkError(Exception):
    """Base of every error the SDK raises on purpose."""


class ConfigError(AisdkError):
    """The configuration is wrong; the message names the key or the value."""


class ModelError(AisdkError):
    """A model call failed. ``retryable`` says whether trying again can help."""

    retryable = False

    def __init__(self, message: str, *, status: Optional[int] = None, retry_after: Optional[float] = None) -> None:
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


class RateLimitError(ModelError):
    """The provider limits the rate (HTTP 429). May carry ``retry_after`` seconds."""

    retryable = True


class ServerError(ModelError):
    """The provider failed (HTTP 5xx, overloaded)."""

    retryable = True


class ModelTimeoutError(ModelError):
    """A model call took longer than allowed."""

    retryable = True


class AuthError(ModelError):
    """The credentials were refused (HTTP 401 or 403). Another model of a fallback chain may still work."""


class InvalidRequestError(ModelError):
    """The provider refused the request itself (HTTP 400 and similar). Trying again, or another model, will not help."""


class ToolError(AisdkError):
    """A tool failed or was called with arguments that do not fit its schema. The model gets the message back."""


class BudgetError(AisdkError):
    """A cap of the budget was reached."""

    def __init__(self, kind: str, limit: float, used: Optional[float] = None) -> None:
        super().__init__(f"budget {kind} exceeded: limit {limit}, used {used}")
        self.kind = kind
        self.limit = limit
        self.used = used


class RunCancelled(AisdkError):
    """The run was cancelled by its caller."""
