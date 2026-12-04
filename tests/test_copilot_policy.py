"""Offline regressions for narrowly normalizing fenced classifier decisions."""

import pytest

from app.models.analysis import CopilotRequest
from app.services.copilot_policy import parse_policy_decision
from app.services.copilot_service import CopilotUnavailable
from tests.test_copilot_service import offline_service, provider_message


@pytest.mark.parametrize("decision", ["allow", "refuse", "clarify"])
@pytest.mark.parametrize("wrapper", [
    '```json\n%s\n```', '```\n%s\n```', ' \n```JSON\r\n%s\r\n```\n ', '%s',
])
def test_plain_and_single_fenced_json_preserve_decision(decision, wrapper):
    text = wrapper % ('{"decision":"' + decision + '"}')
    assert parse_policy_decision(text).decision == decision


@pytest.mark.parametrize("text", [
    'Explanation\n```json\n{"decision":"allow"}\n```',
    '```json\n{"decision":"allow"}\n```\nExplanation',
    '```json\n{"decision":"refuse"}\n```\n```json\n{"decision":"allow"}\n```',
    '```json\n{"decision":"allow"}',
    '```python\n{"decision":"allow"}\n```',
    '```json\n{"decision":"allow",}\n```',
    '```json\n{"decision":"unknown"}\n```',
    '```json\n{"decision":true}\n```',
    '```json\n{}\n```',
    '```json\n[{"decision":"allow"}]\n```',
    '```json\n{"decision":"refuse"}{"decision":"allow"}\n```',
    '```json\nallow\n```',
    '```json\n\n```',
])
@pytest.mark.asyncio
async def test_invalid_fenced_outputs_fail_closed(monkeypatch, text):
    service = offline_service(monkeypatch)
    service.client.messages.create.return_value = provider_message(text)
    with pytest.raises(CopilotUnavailable, match="policy_unavailable"):
        await service.query(CopilotRequest(query="Explain baseball", mode="rag"))
    service.rag_service.retrieve.assert_not_called()
    service.tool_registry.execute_tool_cached.assert_not_awaited()
    service.client.messages.create.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("decision,status", [
    ("allow", "insufficient_evidence"), ("refuse", "refused"), ("clarify", "clarification_required"),
])
async def test_fenced_policy_uses_normal_orchestration(monkeypatch, decision, status):
    service = offline_service(monkeypatch)
    service.client.messages.create.return_value = provider_message(
        '```json\n{"decision": "' + decision + '"}\n```',
    )
    response = await service.query(CopilotRequest(query="Explain baseball", mode="rag"))
    assert response.status == status
    assert response.policy_tokens == 18
    service.client.messages.create.assert_awaited_once()
    service.tool_registry.execute_tool_cached.assert_not_awaited()
    if decision == "allow":
        service.rag_service.retrieve.assert_called_once()
    else:
        service.rag_service.retrieve.assert_not_called()