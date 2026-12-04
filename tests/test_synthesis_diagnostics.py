"""Synthesis diagnostics identify failures without logging model or user content."""

import json

import anthropic
import httpx
import pytest

from app.models.analysis import CopilotRequest
from tests.test_copilot_service import document, grounded_answer, offline_service, provider_message


SECRET = "private-user-provider-content-sentinel"


def failure_details(caplog, response):
    records = [r for r in caplog.records if "Copilot synthesis rejected" in r.getMessage()]
    assert len(records) == 1
    assert records[0].exc_info is None
    assert SECRET not in caplog.text
    data = json.loads(records[0].getMessage().split("diagnostics=", 1)[1])
    assert data["event"] == "copilot_synthesis_failure"
    assert data["request_id"] == response.request_id
    assert data["elapsed_ms"] >= 0
    assert data["evidence_count"] == 1
    assert data["document_sources"] == ["rules_infield_fly"]
    assert response.status == "insufficient_evidence"
    assert response.citations == []
    assert "Synthesis unavailable or invalid evidence references" in response.warnings
    return data


def setup_service(monkeypatch, output, **settings):
    service = offline_service(monkeypatch, **settings)
    service.rag_service.retrieve.return_value = [document(SECRET, source_id="rules_infield_fly")]
    service.client.messages.create.side_effect = [provider_message({"decision": "allow"}), output]
    return service


@pytest.mark.asyncio
@pytest.mark.parametrize("output,stage,reason,error_type", [
    ("```json\n" + json.dumps(grounded_answer("D1", text=SECRET))[:-1] + "\n```",
     "synthesis_json_validation", None, "json_invalid"),
    ({"status": "answered", "private": SECRET}, "synthesis_json_validation", None, "missing"),
    ({"status": "answered", "claims": []}, "status_validation", "missing_claims", None),
    ({"status": "insufficient_evidence", "claims": grounded_answer("D1", text=SECRET)["claims"]},
     "status_validation", "contradictory_status", None),
    (grounded_answer(SECRET, text=SECRET), "citation_validation", "unknown_citation", None),
    (grounded_answer("D1", text=f"{SECRET} https://example.invalid"),
     "claim_validation", "non_plain_text_claim", None),
    (grounded_answer("D1", text=f"{SECRET} 987654321"),
     "claim_validation", "unsupported_numeric_literal", None),
])
@pytest.mark.parametrize("fenced", [False, True])
async def test_synthesis_failure_reports_stage_not_raw_output(monkeypatch, caplog, output, stage, reason, error_type, fenced):
    if fenced and not isinstance(output, str):
        output = "```json\n" + json.dumps(output) + "\n```"
    message = provider_message(output)
    message._request_id = "req_synthesis123"
    message.content[0].type = "text"
    service = setup_service(monkeypatch, message)
    response = await service.query(CopilotRequest(query=SECRET, mode="rag"))
    data = failure_details(caplog, response)
    assert data["stage"] == stage
    assert data.get("rejection_reason") == reason
    assert data["provider_request_id"] == "req_synthesis123"
    assert data["content_block_types"] == ["text"]
    assert data["stop_reason"] == "end_turn"
    assert data["response_chars"] > 0
    assert data["attempt"] == 1
    if error_type:
        assert error_type in data["validation_error_types"]
    if isinstance(output, str):
        assert data["response_shape"] == "markdown_fence"


@pytest.mark.asyncio
async def test_truncated_synthesis_reports_stop_reason(monkeypatch, caplog):
    service = setup_service(monkeypatch, provider_message(SECRET, stop_reason="max_tokens"))
    response = await service.query(CopilotRequest(query=SECRET, mode="rag"))
    data = failure_details(caplog, response)
    assert data["stage"] == "text_extraction"
    assert data["stop_reason"] == "max_tokens"


@pytest.mark.asyncio
async def test_sdk_decode_failure_is_distinct_from_synthesis_validation(monkeypatch, caplog):
    service = setup_service(monkeypatch, json.JSONDecodeError(SECRET, SECRET, 0))
    response = await service.query(CopilotRequest(query=SECRET, mode="rag"))
    data = failure_details(caplog, response)
    assert data["stage"] == "provider_request"
    assert data["exception_type"] == "JSONDecodeError"
    assert "response_shape" not in data


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [401, 429])
async def test_provider_errors_preserve_safe_details_including_exhaustion(monkeypatch, caplog, status):
    http_response = httpx.Response(status, headers={"request-id": "req_error123"},
                                  request=httpx.Request("POST", "https://example.invalid"))
    error_cls = anthropic.AuthenticationError if status == 401 else anthropic.RateLimitError
    error = error_cls(SECRET, response=http_response, body={"error": SECRET})
    service = setup_service(monkeypatch, error, copilot_model_retries=0)
    service.settings.copilot_fallback_model = service.model
    response = await service.query(CopilotRequest(query=SECRET, mode="rag"))
    data = failure_details(caplog, response)
    if status == 429:
        assert data["stage"] == "provider_exhausted"
        data = data["last_provider_error"]
    else:
        assert data["stage"] == "provider_request"
    assert data["provider_status"] == status
    assert data["provider_request_id"] == "req_error123"


@pytest.mark.asyncio
@pytest.mark.parametrize("wrapper", ["%s", "```json\n%s\n```", "```\n%s\n```", " \n```JSON\r\n%s\r\n```\n"])
async def test_successful_synthesis_does_not_log_raw_answer(monkeypatch, caplog, wrapper):
    output = wrapper % json.dumps(grounded_answer("D1", text=SECRET))
    service = setup_service(monkeypatch, provider_message(output))
    response = await service.query(CopilotRequest(query=SECRET, mode="rag"))
    assert response.status == "answered"
    assert SECRET not in caplog.text
    assert "copilot_synthesis_failure" not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("wrapper", [
    "Explanation\n```json\n%s\n```", "```json\n%s\n```\nExplanation",
    "```json\n%s\n```\n```json\n{}\n```", "```python\n%s\n```",
    "```json\n%s", "```json\n[%s]\n```", "```json\n%s {}\n```",
])
async def test_ambiguous_envelopes_remain_rejected(monkeypatch, caplog, wrapper):
    output = wrapper % json.dumps(grounded_answer("D1", text=SECRET))
    service = setup_service(monkeypatch, provider_message(output))
    response = await service.query(CopilotRequest(query=SECRET, mode="rag"))
    data = failure_details(caplog, response)
    assert data["stage"] == "synthesis_json_validation"


@pytest.mark.asyncio
async def test_fenced_insufficient_evidence_is_valid_abstention(monkeypatch, caplog):
    output = '```json\n{"status":"insufficient_evidence","claims":[]}\n```'
    service = setup_service(monkeypatch, provider_message(output))
    response = await service.query(CopilotRequest(query=SECRET, mode="rag"))
    assert response.status == "insufficient_evidence"
    assert "Synthesis unavailable or invalid evidence references" not in response.warnings
    assert "copilot_synthesis_failure" not in caplog.text