"""Verify provider construction and transport safety without sending requests."""

import ssl
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import anthropic
import pytest

from app.services.copilot_service import CopilotUnavailable
from tests.test_copilot_service import offline_service, provider_message


@pytest.mark.asyncio
async def test_real_sdk_constructs_with_verified_async_transport(monkeypatch):
    factory = anthropic.AsyncAnthropic
    service = offline_service(monkeypatch)
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.setattr(anthropic, "AsyncAnthropic", factory)
    service.client = None
    try:
        client = service._get_client()
        assert isinstance(client, factory)
        assert client.max_retries == 0
        assert client.timeout == service.settings.copilot_model_timeout_ms / 1000
        assert client._client.follow_redirects is False
        assert service._owns_client
        assert service._get_client() is client
    finally:
        await service._close_client()
    assert service.client is None
    assert client.is_closed()


@pytest.mark.asyncio
async def test_custom_ca_is_honored_without_weakening_tls(monkeypatch):
    service = offline_service(monkeypatch)
    service.client = None
    service.settings.anthropic_ca_bundle_path = "/trusted/ca.pem"
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context_factory = MagicMock(return_value=context)
    transport = SimpleNamespace(aclose=AsyncMock())
    transport_factory = MagicMock(return_value=transport)
    monkeypatch.setattr("app.services.copilot_service.ssl.create_default_context", context_factory)
    monkeypatch.setattr(anthropic, "DefaultAsyncHttpxClient", transport_factory)
    provider = SimpleNamespace(close=AsyncMock())
    monkeypatch.setattr(anthropic, "AsyncAnthropic", MagicMock(return_value=provider))
    assert service._get_client() is provider
    context_factory.assert_called_once_with(cafile="/trusted/ca.pem")
    assert transport_factory.call_args.kwargs["verify"] is context
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname
    await service._close_client()
    provider.close.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("missing_key", [True, False])
async def test_bad_provider_configuration_fails_before_client_construction(monkeypatch, missing_key):
    service = offline_service(monkeypatch)
    service.client = None
    if missing_key:
        service.settings.anthropic_api_key = None
    else:
        service.settings.anthropic_ssl_verify = False
    with pytest.raises(CopilotUnavailable):
        service._get_client()
    anthropic.AsyncAnthropic.assert_not_called()


@pytest.mark.asyncio
async def test_constructor_failure_closes_orphan_transport(monkeypatch):
    service = offline_service(monkeypatch)
    service.client = None
    transport = SimpleNamespace(aclose=AsyncMock())
    monkeypatch.setattr(anthropic, "DefaultAsyncHttpxClient", MagicMock(return_value=transport))
    monkeypatch.setattr(anthropic, "AsyncAnthropic", MagicMock(side_effect=TypeError("sdk-error")))
    from app.models.analysis import CopilotRequest
    with pytest.raises(CopilotUnavailable, match="policy_unavailable"):
        await service.query(CopilotRequest(query="Explain baseball"))
    transport.aclose.assert_awaited_once()


@pytest.mark.asyncio
async def test_owned_client_closed_after_policy_refusal(monkeypatch):
    service = offline_service(monkeypatch)
    service._owns_client = True
    client = service.client
    client.messages.create.return_value = provider_message({"decision": "refuse"})
    from app.models.analysis import CopilotRequest
    result = await service.query(CopilotRequest(query="Unrelated question"))
    assert result.status == "refused"
    client.close.assert_awaited_once()
    assert service.client is None