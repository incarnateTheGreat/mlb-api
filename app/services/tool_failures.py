"""Safe, typed transport failure classification; no upstream text in tool results."""

import math
import ssl
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx
from pydantic import ValidationError

ERROR_CODES = frozenset({"timeout", "network_error", "upstream_unavailable",
                         "upstream_rejected", "invalid_data", "tool_failed"})


def _certificate_failure(exc: Exception) -> bool:
    seen = set()
    cause: BaseException | None = exc
    while cause is not None and id(cause) not in seen:
        seen.add(id(cause))
        if isinstance(cause, ssl.SSLCertVerificationError):
            return True
        cause = cause.__cause__ or cause.__context__
    return False


def _retry_after(value: str) -> float | None:
    """Respect a server delay only within the existing five-second backoff cap.

    Longer or unparseable hints stop retries, rather than retrying prematurely.
    """
    try:
        delay = float(value)
    except ValueError:
        try:
            deadline = parsedate_to_datetime(value)
            if deadline.tzinfo is None:
                return None
            delay = (deadline - datetime.now(timezone.utc)).total_seconds()
        except (ValueError, TypeError, OverflowError):
            return None
    if not math.isfinite(delay) or delay > 5:
        return None
    return max(0.0, delay)


def tool_failure(exc: Exception) -> dict:
    code, retryable = "tool_failed", False
    delay = None
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        code, retryable = "timeout", True
    elif isinstance(exc, httpx.HTTPStatusError):
        retryable = exc.response.status_code in {408, 429, 500, 502, 503, 504}
        code = "upstream_unavailable" if retryable else "upstream_rejected"
        hint = exc.response.headers.get("Retry-After")
        if retryable and hint is not None:
            delay = _retry_after(hint)
            retryable = delay is not None
    elif isinstance(exc, (httpx.NetworkError, httpx.RemoteProtocolError)):
        code, retryable = "network_error", not _certificate_failure(exc)
    elif isinstance(exc, (ValueError, TypeError, ValidationError)):
        code = "invalid_data"
    result = {"success": False, "error": "Tool evidence unavailable",
              "error_code": code, "retryable": retryable}
    if delay is not None:
        result["retry_after_seconds"] = delay
    return result