"""Bound analysis request bodies before CSRF, JSON decoding, or validation.

Pure ASGI: buffer at most the configured byte limit (16 KiB by default) and
apply one deadline to the entire read, not a fresh timeout for every chunk.
This does not limit generation concurrency or provide distributed protection.
"""

import asyncio

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.config import get_settings


class _BodyTooLarge(Exception):
    pass


class AIRequestLimitsMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        *,
        max_request_bytes: int | None = None,
        body_timeout_ms: int | None = None,
    ) -> None:
        self.app = app
        if max_request_bytes is None:
            max_request_bytes = get_settings().copilot_max_request_bytes
        if body_timeout_ms is None:
            body_timeout_ms = get_settings().copilot_request_body_timeout_ms
        self.max_request_bytes = max_request_bytes
        self.body_timeout_ms = body_timeout_ms
        if self.max_request_bytes <= 0 or self.body_timeout_ms <= 0:
            raise ValueError("Request body limits must be positive")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "").rstrip("/")
        if (
            scope["type"] != "http"
            or scope.get("method") != "POST"
            or not (path == "/analysis" or path.startswith("/analysis/"))
        ):
            await self.app(scope, receive, send)
            return

        declaration_error = self._check_content_length(scope)
        if declaration_error is not None:
            status, detail = declaration_error
            await self._reject(scope, receive, send, status, detail)
            return

        try:
            async with asyncio.timeout(self.body_timeout_ms / 1000):
                body = await self._read_body(receive)
        except _BodyTooLarge:
            await self._reject(scope, receive, send, 413, "Request body too large")
            return
        except TimeoutError:
            await self._reject(scope, receive, send, 408, "Request body read timed out")
            return
        if body is None:  # Client disconnected before completing the body.
            return

        replayed = False

        async def replay() -> Message:
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        await self.app(scope, replay, send)

    def _check_content_length(self, scope: Scope) -> tuple[int, str] | None:
        # Do not trust Content-Length as the actual size, but reject excessive
        # declarations without reading. Compare decimal strings to avoid parsing
        # arbitrarily large integers. Invalid/conflicting declarations fail closed.
        declared: bytes | None = None
        limit = str(self.max_request_bytes).encode("ascii")
        for name, value in scope.get("headers", []):
            if name.lower() != b"content-length":
                continue
            value = value.strip()
            if not value.isdigit():
                return 400, "Invalid request body length"
            normalized = value.lstrip(b"0") or b"0"
            if len(normalized) > len(limit) or (len(normalized) == len(limit) and normalized > limit):
                return 413, "Request body too large"
            if declared is not None and declared != normalized:
                return 400, "Invalid request body length"
            declared = normalized
        return None

    async def _read_body(self, receive: Receive) -> bytes | None:
        body = bytearray()
        deadline = asyncio.get_running_loop().time() + self.body_timeout_ms / 1000
        while True:
            message = await receive()
            # Also check the clock when receive() completes without yielding.
            if asyncio.get_running_loop().time() >= deadline:
                raise TimeoutError
            if message["type"] == "http.disconnect":
                return None
            chunk = message.get("body", b"")
            if len(body) + len(chunk) > self.max_request_bytes:
                raise _BodyTooLarge
            body.extend(chunk)
            if not message.get("more_body", False):
                return bytes(body)

    @staticmethod
    async def _reject(scope: Scope, receive: Receive, send: Send, status: int, detail: str) -> None:
        # Fixed messages only: no input, headers, secrets, or exception text.
        await JSONResponse({"detail": detail}, status_code=status)(scope, receive, send)