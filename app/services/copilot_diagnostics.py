"""Allowlisted AI diagnostics; never serialize provider bodies or exceptions."""

import json
import re

import anthropic
from pydantic import ValidationError

from app.services.corpus_ingestion import APPROVED_SOURCES


def evidence_metadata(evidence) -> dict:
    """Log approved corpus identifiers and counts, never passages or tool inputs."""
    sources = {item.citation.source_id for item in evidence
               if item.citation.source_type == "document"}
    return {
        "evidence_count": len(evidence),
        "evidence_chars": sum(len(item.content) for item in evidence),
        "document_sources": sorted(source for source in sources if source in APPROVED_SOURCES),
        "unknown_document_source_count": len(sources.difference(APPROVED_SOURCES)),
    }


def safe_label(value: object) -> str:
    """Bound trusted configuration/class labels and prevent multiline log injection."""
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", value):
        return value
    return "unknown"


def provider_request_id(value: object) -> str | None:
    # Do not log arbitrary header contents, even when supplied as a request ID.
    if isinstance(value, str) and re.fullmatch(r"req_[A-Za-z0-9_-]{1,100}", value):
        return value
    return None


def message_metadata(message) -> dict:
    """Only enums/counts, never text, thinking, tool arguments, or model fields."""
    stop = getattr(message, "stop_reason", None)
    known_stops = ("end_turn", "max_tokens", "stop_sequence", "tool_use", "pause_turn", "refusal")
    content = getattr(message, "content", None)
    blocks = content if isinstance(content, list) else []
    known_types = ("text", "thinking", "redacted_thinking", "tool_use", "server_tool_use", "web_search_tool_result")
    types = {getattr(block, "type", None) if getattr(block, "type", None) in known_types else "other"
             for block in blocks}
    return {
        "provider_request_id": provider_request_id(getattr(message, "_request_id", None)),
        "stop_reason": stop if stop in known_stops else "other",
        "content_block_count": len(blocks),
        "content_block_types": sorted(types),
    }


def text_metadata(text: str) -> dict:
    stripped = text.strip()
    if not stripped:
        shape = "empty"
    elif stripped.startswith("```"):
        shape = "markdown_fence"
    elif stripped.startswith("{"):
        shape = "object_like"
    elif stripped.startswith("["):
        shape = "array_like"
    else:
        shape = "other"
    return {"response_chars": len(text), "response_shape": shape}


def exception_metadata(exc: Exception) -> dict:
    details = {"exception_type": safe_label(type(exc).__name__)}
    cause = exc.__cause__
    if cause is not None:
        details["cause_type"] = safe_label(type(cause).__name__)
    if isinstance(exc, anthropic.APIStatusError):
        details["provider_status"] = exc.status_code
        details["provider_request_id"] = provider_request_id(exc.request_id)
    if isinstance(exc, json.JSONDecodeError):
        # msg/doc can contain sensitive provider data; numeric position is sufficient.
        details["json_error"] = {"line": exc.lineno, "column": exc.colno, "position": exc.pos}
    if isinstance(exc, ValidationError):
        errors = exc.errors(include_input=False, include_context=False, include_url=False)
        known_types = ("json_invalid", "missing", "literal_error", "extra_forbidden", "string_type", "model_type")
        details["validation_error_count"] = len(errors)
        details["validation_error_types"] = sorted({
            error["type"] if error["type"] in known_types else "other" for error in errors
        })
    return details