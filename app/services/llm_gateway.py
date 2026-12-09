"""The single path to the model provider: verified TLS, bounded retries, model fallback.

One gateway instance is one unit of work. It builds its client lazily and must be
closed (or used as an async context manager) so transports never outlive a request.
Diagnostics are filled in place with safe metadata only; never prompts or outputs.
"""

import asyncio
import logging
import os
import ssl
from dataclasses import dataclass
from pathlib import Path

import anthropic
import truststore

from app.config import Settings, get_settings
from app.services.copilot_diagnostics import exception_metadata, message_metadata, safe_label

logger = logging.getLogger(__name__)

RETRYABLE_ERRORS = (anthropic.APIConnectionError, anthropic.RateLimitError, anthropic.InternalServerError)


class LLMUnavailable(Exception):
    """Machine-readable failure code; never carries provider exception text."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Generation:
    text: str
    model: str
    input_tokens: int
    output_tokens: int
    truncated: bool

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


def message_text(message) -> str:
    if getattr(message, "stop_reason", None) == "max_tokens":
        raise ValueError("Truncated provider output")
    return _joined_text(message)


def _joined_text(message) -> str:
    return "\n".join(block.text for block in message.content if getattr(block, "text", None))


class LLMGateway:
    def __init__(self, settings: Settings | None = None, *, timeout_ms: int | None = None) -> None:
        self.settings = settings or get_settings()
        self.timeout_ms = timeout_ms
        self.client = None
        self.owns_client = False
        self.transport = None

    async def __aenter__(self) -> "LLMGateway":
        return self

    async def __aexit__(self, *exc_info) -> None:
        await self.close()

    def get_client(self):
        if self.client is None:
            if not self.settings.anthropic_api_key:
                raise LLMUnavailable("provider_unavailable")
            # Do not silently downgrade transport security.
            if not self.settings.anthropic_ssl_verify:
                raise LLMUnavailable("secure_transport_required")
            ca_bundle = self.settings.anthropic_ca_bundle_path or os.environ.get("SSL_CERT_FILE")
            verify = (
                ssl.create_default_context(cafile=str(Path(ca_bundle).expanduser()))
                if ca_bundle else truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            )
            timeout = (self.timeout_ms or self.settings.copilot_model_timeout_ms) / 1000
            self.transport = anthropic.DefaultAsyncHttpxClient(
                verify=verify, follow_redirects=False, timeout=timeout,
            )
            self.client = anthropic.AsyncAnthropic(
                api_key=self.settings.anthropic_api_key,
                http_client=self.transport,
                max_retries=0,  # Avoid multiplicative SDK + application retries.
                timeout=timeout,
            )
            self.owns_client = True
        return self.client

    async def close(self) -> None:
        resource = self.client if self.owns_client else self.transport
        if resource is None:
            return  # Injected clients belong to their caller.
        try:
            # Cleanup has its own small bound, including on request cancellation.
            async with asyncio.timeout(1):
                if self.owns_client:
                    await resource.close()
                else:
                    await resource.aclose()
        except Exception as exc:
            logger.warning("LLM transport cleanup failed (%s)", type(exc).__name__)
        finally:
            self.client = None
            self.transport = None
            self.owns_client = False

    async def generate(
        self, prompt: str, *, system: str | None, max_tokens: int, models: list[str],
        retries: int, backoff_ms: int, diagnostics: dict | None = None,
    ) -> Generation:
        """Try each model in order, retrying only transient provider errors.

        Truncated output is returned with `truncated=True` so callers can still record
        usage; callers must not treat truncated text as an answer.

        No sampling parameters: anthropic 2.x removed `temperature` from
        `messages.create`, and passing it raises TypeError before any request is sent.
        """
        diagnostics = diagnostics if diagnostics is not None else {}
        options = {"system": system} if system else {}
        for model in dict.fromkeys(filter(None, models)):
            for attempt in range(max(1, retries + 1)):
                diagnostics.update(model=safe_label(model), attempt=attempt + 1, stage="client_initialization")
                try:
                    client = self.get_client()
                    diagnostics["stage"] = "provider_request"
                    message = await client.messages.create(
                        model=model, max_tokens=max_tokens,
                        messages=[{"role": "user", "content": prompt}], **options,
                    )
                    diagnostics["stage"] = "response_metadata"
                    diagnostics.update(message_metadata(message))
                    diagnostics["stage"] = "usage_extraction"
                    input_tokens, output_tokens = message.usage.input_tokens, message.usage.output_tokens
                    diagnostics["stage"] = "text_extraction"
                    return Generation(
                        text=_joined_text(message), model=model,
                        input_tokens=input_tokens, output_tokens=output_tokens,
                        truncated=getattr(message, "stop_reason", None) == "max_tokens",
                    )
                except RETRYABLE_ERRORS as exc:
                    diagnostics["last_provider_error"] = exception_metadata(exc)
                    if attempt < retries:
                        diagnostics["stage"] = "retry_backoff"
                        await asyncio.sleep(min(5, backoff_ms / 1000 * 2 ** attempt))
        diagnostics["stage"] = "provider_exhausted"
        raise LLMUnavailable("provider_unavailable")
