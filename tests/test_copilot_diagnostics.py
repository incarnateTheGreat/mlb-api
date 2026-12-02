"""Policy failure diagnostics are useful without leaking inputs or provider bodies."""

import asyncio
import json
from types import SimpleNamespace

import anthropic
import httpx
import pytest
from pydantic import ValidationError

from app.models.analysis import CopilotRequest
from app.services.copilot_diagnostics import exception_metadata
from app.services.copilot_policy import PolicyDecision
from app.services.copilot_service import CopilotUnavailable
from tests.test_copilot_service import offline_service, provider_message


SECRET = "private-prompt-key-output-sentinel"


def diagnostics(caplog):
    records = [r for r in caplog.records if "diagnostics=" in r.getMessage()]
    assert len(records) == 1
    assert records[0].exc_info is None
    assert SECRET not in caplog.text
    return json.loads(records[0].getMessage().split("diagnostics=", 1)[1])


async def assert_closed(service):
    with pytest.raises(CopilotUnavailable) as error:
        await service.query(CopilotRequest(query=f"Explain baseball {SECRET}", mode="rag"))
    assert error.value.code == "policy_unavailable"
    assert error.value.status_code == 503
    service.rag_service.retrieve.assert_not_called()
    service.tool_registry.execute_tool_cached.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("body,shape", [
    ("", "empty"),
    (f"```json\n{{\"decision\":\"allow\",\"private\":\"{SECRET}\"}}\n```", "markdown_fence"),
    (f'{{"decision": "{SECRET}"', "object_like"),
    (f"[{SECRET}", "array_like"),
    (SECRET, "other"),
])
async def test_policy_json_error_has_position_and_shape_not_content(monkeypatch, caplog, body, shape):
    service = offline_service(monkeypatch)
    message = provider_message(body)
    message.content[0].type = "text"
    message._request_id = "req_test123"
    service.client.messages.create.return_value = message

    await assert_closed(service)

    data = diagnostics(caplog)
    assert data["event"] == "copilot_policy_failure"
    assert data["stage"] == "policy_json_parsing"
    assert data["exception_type"] == "JSONDecodeError"
    assert data["response_chars"] == len(body)
    assert data["response_shape"] == shape
    assert data["content_block_types"] == ["text"]
    assert data["content_block_count"] == 1
    assert data["provider_request_id"] == "req_test123"
    assert data["stop_reason"] == "end_turn"
    assert data["json_error"]["line"] >= 1
    assert data["json_error"]["column"] >= 1
    assert data["json_error"]["position"] >= 0
    assert data["elapsed_ms"] >= 0
    assert data["model"] == service.model
    assert data["timeout_ms"] == service.settings.copilot_policy_timeout_ms
    assert data["max_tokens"] == service.settings.copilot_policy_max_tokens
    assert len(data["request_id"]) == 36
    service.client.messages.create.assert_awaited_once()


@pytest.mark.asyncio
async def test_sdk_json_decode_error_is_distinct_from_policy_parse(monkeypatch, caplog):
    service = offline_service(monkeypatch)
    service.client.messages.create.side_effect = json.JSONDecodeError(SECRET, SECRET, 0)
    await assert_closed(service)
    data = diagnostics(caplog)
    assert data["stage"] == "provider_request"
    assert data["exception_type"] == "JSONDecodeError"
    assert "response_chars" not in data


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [401, 403, 404, 429, 500])
async def test_provider_http_failure_logs_status_and_safe_id_only(monkeypatch, caplog, status):
    service = offline_service(monkeypatch)
    response = httpx.Response(status, headers={"request-id": "req_offline123"},
                              request=httpx.Request("POST", f"https://example.invalid/{SECRET}"))
    service.client.messages.create.side_effect = anthropic.APIStatusError(
        SECRET, response=response, body={"error": SECRET},
    )
    await assert_closed(service)
    data = diagnostics(caplog)
    assert data["stage"] == "provider_request"
    assert data["provider_status"] == status
    assert data["provider_request_id"] == "req_offline123"


@pytest.mark.asyncio
@pytest.mark.parametrize("missing_key", [True, False])
async def test_client_configuration_failure_is_identified(monkeypatch, caplog, missing_key):
    service = offline_service(monkeypatch)
    service.client = None
    if missing_key:
        service.settings.anthropic_api_key = None
    else:
        service.settings.anthropic_ssl_verify = False
    await assert_closed(service)
    data = diagnostics(caplog)
    assert data["stage"] == "client_initialization"
    assert data["configuration_error"] == ("provider_unavailable" if missing_key else "secure_transport_required")
    anthropic.AsyncAnthropic.assert_not_called()


@pytest.mark.asyncio
async def test_truncated_output_identifies_extraction_and_stop_reason(monkeypatch, caplog):
    service = offline_service(monkeypatch)
    service.client.messages.create.return_value = provider_message(SECRET, stop_reason="max_tokens")
    await assert_closed(service)
    data = diagnostics(caplog)
    assert data["stage"] == "text_extraction"
    assert data["stop_reason"] == "max_tokens"


@pytest.mark.asyncio
async def test_untrusted_metadata_is_not_logged(monkeypatch, caplog):
    service = offline_service(monkeypatch)
    message = provider_message(SECRET, stop_reason=SECRET)
    message._request_id = f"req_{SECRET}\nforged-log"
    message.content = [SimpleNamespace(type=SECRET, text=SECRET)]
    service.client.messages.create.return_value = message
    await assert_closed(service)
    data = diagnostics(caplog)
    assert data["content_block_types"] == ["other"]
    assert data["stop_reason"] == "other"
    assert data["provider_request_id"] is None


@pytest.mark.asyncio
async def test_policy_timeout_preserves_failure_stage(monkeypatch, caplog):
    service = offline_service(monkeypatch, copilot_policy_timeout_ms=1)

    async def delayed(**kwargs):
        await asyncio.sleep(10)

    service.client.messages.create.side_effect = delayed
    await assert_closed(service)
    data = diagnostics(caplog)
    assert data["stage"] == "provider_request"
    assert data["exception_type"] == "TimeoutError"


def test_validation_diagnostics_exclude_values_and_field_names():
    with pytest.raises(ValidationError) as error:
        PolicyDecision.model_validate({"decision": SECRET, SECRET: SECRET})
    data = exception_metadata(error.value)
    assert data["validation_error_count"] == 2
    assert data["validation_error_types"] == ["extra_forbidden", "literal_error"]
    assert SECRET not in json.dumps(data)


@pytest.mark.asyncio
async def test_valid_decision_does_not_log_provider_output(monkeypatch, caplog):
    service = offline_service(monkeypatch)
    service.client.messages.create.return_value = provider_message({"decision": "refuse"})
    response = await service.query(CopilotRequest(query=SECRET))
    assert response.status == "refused"
    assert "copilot_policy_failure" not in caplog.text
    assert SECRET not in caplog.text