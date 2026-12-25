from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional

if TYPE_CHECKING:
    from ._models import Decision


class EhriError(Exception):
    """Base class for every error raised by the Ehri SDK."""

    def __init__(
        self,
        message: str,
        *,
        status: Optional[int] = None,
        code: Optional[str] = None,
        body: Any = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
        self.body = body

    def __str__(self) -> str:
        parts = [self.message]
        if self.code:
            parts.append(f"(code={self.code}")
            parts[-1] += f", status={self.status})" if self.status else ")"
        return " ".join(parts)


class EhriConnectionError(EhriError):
    """Ehri could not be reached (network failure or timeout)."""


class BadRequestError(EhriError):
    """400: the request was malformed or failed validation."""


class AuthenticationError(EhriError):
    """401: the API key is missing, malformed, expired, or revoked."""


class PermissionDeniedError(EhriError):
    """403: the API key's scope does not allow this action (e.g. an agent key managing keys)."""


class NotFoundError(EhriError):
    """404: the session, record, or key does not exist for this tenant."""


class ConflictError(EhriError):
    """409: the action conflicts with current state (e.g. revoking the last admin key)."""


class RateLimitError(EhriError):
    """429: the key exceeded its per-minute request limit."""

    def __init__(self, message: str, *, retry_after: float = 1.0, **kw: Any) -> None:
        super().__init__(message, **kw)
        self.retry_after = retry_after


class ServiceUnavailableError(EhriError):
    """5xx: Ehri could not complete the request. For evaluations, nothing was recorded."""


class InputBlocked(EhriError):
    """Raised by ``Decision.raise_if_blocked()`` when an input must not reach the model."""

    def __init__(self, decision: "Decision") -> None:
        codes = ", ".join(f.code for f in decision.findings) or (
            "service unavailable" if decision.degraded else "no findings"
        )
        super().__init__(f"Ehri blocked this input ({codes}).", code="input_blocked")
        self.decision = decision


_STATUS_MAP = {
    400: BadRequestError,
    401: AuthenticationError,
    403: PermissionDeniedError,
    404: NotFoundError,
    409: ConflictError,
}


def error_from_response(status: int, body: Any, headers: Any) -> EhriError:
    err = body.get("error", {}) if isinstance(body, dict) else {}
    message = err.get("message") or f"Ehri returned HTTP {status}."
    code = err.get("code")
    if status == 429:
        try:
            retry_after = float(headers.get("retry-after", "1"))
        except (TypeError, ValueError):
            retry_after = 1.0
        return RateLimitError(message, retry_after=retry_after, status=status, code=code, body=body)
    if status >= 500:
        return ServiceUnavailableError(message, status=status, code=code, body=body)
    cls = _STATUS_MAP.get(status, EhriError)
    return cls(message, status=status, code=code, body=body)
