"""Evidence guards are necessary checks, not a claim of semantic entailment."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from app.models.analysis import CopilotRequest
from app.services import tools
from app.services.rag_service import RAGService
from tests.test_copilot_service import document, grounded_answer, offline_service, provider_message


@pytest.mark.asyncio
@pytest.mark.parametrize("claim", [
    "The player hit 999 home runs.", "<script>alert(1)</script>",
    "Visit https://untrusted.invalid", "   ",
])
async def test_unsupported_numbers_and_unsafe_rendering_abstain(monkeypatch, claim):
    service = offline_service(monkeypatch)
    service.rag_service.retrieve.return_value = [document("The player hit 12 home runs.")]
    service.client.messages.create.side_effect = [
        provider_message({"decision": "allow"}), provider_message(grounded_answer("D1", text=claim)),
    ]
    response = await service.query(CopilotRequest(query="Explain these baseball stats", mode="rag"))
    assert response.status == "insufficient_evidence"
    assert response.citations == []


@pytest.mark.asyncio
async def test_supported_numeric_literals_survive_validation(monkeypatch):
    service = offline_service(monkeypatch)
    service.rag_service.retrieve.return_value = [document("The player hit 12 home runs in 2024.")]
    service.client.messages.create.side_effect = [
        provider_message({"decision": "allow"}),
        provider_message(grounded_answer("D1", text="The player hit 12 home runs in 2024.")),
    ]
    response = await service.query(CopilotRequest(query="Explain these baseball stats", mode="rag"))
    assert response.status == "answered"


@pytest.mark.asyncio
@pytest.mark.parametrize("name,arguments", [
    ("run_sql", {"sql": "SELECT secret"}),
    ("get_game_summary", {"game_pk": True}),
    ("get_game_summary", {"game_pk": 1, "url": "https://untrusted.invalid"}),
    ("get_game_summary", {"game_pk": None}),
    ("get_team_schedule", {"team_id": 1, "start_date": "2020-01-01", "end_date": "2024-01-01"}),
    ("get_player_stat_split", {"player_id": 1, "season": 2024, "split_type": "arbitrary"}),
])
async def test_tool_boundary_revalidates_inputs_before_cache_or_network(monkeypatch, name, arguments):
    service = offline_service(monkeypatch)
    monkeypatch.setattr(tools, "get_settings", lambda: service.settings)
    monkeypatch.setattr(tools, "get_mlb_client", MagicMock())
    registry = tools.ToolRegistry()
    fake = MagicMock(execute=AsyncMock())
    registry.tools[name] = fake  # Registration alone cannot extend the fixed allowlist.
    registry.cache[registry._make_cache_key(name, arguments)] = {"success": True, "data": {}}
    for method in (registry.execute_tool, registry.execute_tool_cached):
        result = await method(name, **arguments)
        assert not result["success"]
    fake.execute.assert_not_awaited()


def test_real_retrieval_preserves_full_passage(monkeypatch):
    service = offline_service(monkeypatch)
    monkeypatch.setattr("app.services.rag_service.get_settings", lambda: service.settings)
    rag = RAGService()
    results = rag.retrieve("infield fly rule")
    assert results
    assert all(result.text for result in results)
    assert any(len(result.text) > len(result.snippet) for result in results)