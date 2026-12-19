"""Exercise the real router/middleware without database startup or external requests."""

from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.routers import analysis
from app.services.copilot_service import get_copilot_service
from tests.test_copilot_service import offline_service, provider_message


@pytest.fixture
def endpoint(monkeypatch):
    service = offline_service(monkeypatch)
    monkeypatch.setattr(analysis, "get_settings", lambda: service.settings)
    app.dependency_overrides[get_copilot_service] = lambda: service
    client = TestClient(app)
    token = client.get("/auth/bootstrap").cookies["csrf_token"]
    client.headers["X-CSRF-Token"] = token
    try:
        yield client, service
    finally:
        client.close()
        app.dependency_overrides.pop(get_copilot_service, None)


def test_query_policy_refusal_is_structured(endpoint):
    client, service = endpoint
    service.client.messages.create.return_value = provider_message({"decision": "refuse"})
    result = client.post("/analysis/copilot/query", json={"query": "Unrelated question"})
    assert result.status_code == 200
    assert result.json()["status"] == "refused"
    assert result.json()["citations"] == []
    service.tool_registry.execute_tool_cached.assert_not_awaited()


@pytest.mark.parametrize("body", [
    {"query": "secret-input", "mode": "execute_sql"},
    {"query": "secret-input", "context": {"sql": "secret-sql"}},
    {"query": " "},
])
def test_invalid_requests_do_not_echo_inputs_or_invoke_policy(endpoint, body):
    client, service = endpoint
    result = client.post("/analysis/copilot/query", json=body)
    assert result.status_code == 422
    assert result.json() == {"detail": {"code": "invalid_ai_request"}}
    service.client.messages.create.assert_not_awaited()


def test_body_limit_runs_before_parsing(endpoint):
    client, service = endpoint
    result = client.post("/analysis/copilot/query", content=b"x" * 17000)
    assert result.status_code == 413
    service.client.messages.create.assert_not_awaited()


def test_protected_query_still_requires_csrf(endpoint):
    client, service = endpoint
    del client.headers["X-CSRF-Token"]
    assert client.post("/analysis/copilot/query", json={"query": "Baseball"}).status_code == 403
    service.client.messages.create.assert_not_awaited()


@pytest.mark.parametrize("production,enabled", [(False, False), (True, False), (True, True)])
def test_disabled_and_production_trace_never_execute(endpoint, production, enabled):
    client, service = endpoint
    service.settings.railway_environment = "production" if production else None
    service.settings.copilot_trace_enabled = enabled
    result = client.post("/analysis/copilot/trace", json={"query": "Baseball"})
    assert result.status_code == 404
    service.client.messages.create.assert_not_awaited()
    service.rag_service.retrieve.assert_not_called()


def test_local_trace_and_query_share_quotas_despite_session_and_forwarded_header(endpoint):
    client, service = endpoint
    service.settings.copilot_trace_enabled = True
    service.rate_limiter.per_minute_limit = 1
    service.client.messages.create.return_value = provider_message({"decision": "refuse"})
    body = {"query": "Baseball", "session_id": "first"}
    first = client.post("/analysis/copilot/trace", json=body)
    assert first.status_code == 200
    assert first.json()["final_response"]["status"] == "refused"
    assert first.json()["request_id"] == first.json()["final_response"]["request_id"]
    body["session_id"] = "rotated"
    second = client.post("/analysis/copilot/query", json=body, headers={"X-Forwarded-For": "203.0.113.99"})
    assert second.status_code == 429
    assert second.json()["detail"]["code"] == "rate_limit_exceeded"
    service.client.messages.create.assert_awaited_once()
    service.rag_service.retrieve.assert_not_called()


def test_custom_endpoint_cannot_bypass_policy(endpoint):
    client, service = endpoint
    result = client.post("/analysis/custom", json={"context": "private-context", "question": "Anything"})
    assert result.status_code == 410
    service.client.messages.create.assert_not_awaited()


def test_provider_failure_has_safe_503(endpoint):
    client, service = endpoint
    service.client.messages.create.side_effect = RuntimeError("credential-secret")
    result = client.post("/analysis/copilot/query", json={"query": "Baseball"})
    assert result.status_code == 503
    assert result.json() == {"detail": {"code": "policy_unavailable"}}
    assert "credential-secret" not in result.text


def test_unexpected_error_is_sanitized(endpoint):
    client, service = endpoint
    service.query = AsyncMock(side_effect=RuntimeError("private-detail"))
    result = client.post("/analysis/copilot/query", json={"query": "Baseball"})
    assert result.status_code == 503
    assert result.json() == {"detail": {"code": "copilot_unavailable"}}


def test_openapi_exposes_policy_and_typed_context(endpoint):
    client, _ = endpoint
    schema = client.get("/openapi.json").json()["components"]["schemas"]
    assert schema["CopilotRequest"]["properties"]["mode"]["enum"] == ["auto", "tool", "rag", "hybrid"]
    assert schema["CopilotRequest"]["properties"]["query"]["maxLength"] == 2000
    assert schema["CopilotContext"]["additionalProperties"] is False
    assert "refused" in schema["CopilotResponse"]["properties"]["status"]["enum"]