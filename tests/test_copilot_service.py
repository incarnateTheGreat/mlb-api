"""Offline orchestration regressions and shared fake-provider setup."""

import json
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import anthropic
import httpx
import pytest

from app.config import Settings
from app.models.analysis import CopilotContext, CopilotRequest
from app.services import copilot_service, rate_limiter
from app.services.copilot_service import CopilotService, ExecutionSlots
from app.services.rag_service import RetrievalResult
from app.services.tools import ToolType


def provider_message(body, *, input_tokens=12, output_tokens=6, stop_reason="end_turn"):
    """The small part of an Anthropic message consumed by the service."""
    return SimpleNamespace(
        usage=SimpleNamespace(input_tokens=input_tokens, output_tokens=output_tokens),
        content=[SimpleNamespace(text=body if isinstance(body, str) else json.dumps(body))],
        stop_reason=stop_reason,
    )


def grounded_answer(*evidence_ids, text="A supported baseball statement."):
    return {"status": "answered", "claims": [{"text": text, "evidence_ids": list(evidence_ids)}]}


def document(text="The World Series is the championship series of MLB.", *, source_id="doc:rules"):
    return RetrievalResult(
        chunk_id=f"{source_id}:0", source_id=source_id, title="Baseball reference",
        url="https://www.mlb.com/glossary", section="Rules", snippet=text[:200],
        score=0.72, text=text,
    )


def game_result():
    return {
        "success": True, "cached": False,
        "data": {
            "game_id": 777428, "status": {"detailed_state": "Final"},
            "home_team": {"name": "Los Angeles Angels", "runs": 2},
            "away_team": {"name": "Houston Astros", "runs": 3},
        },
    }


def offline_service(monkeypatch, **settings_overrides):
    """Never read deployment settings, create real clients, or share quota state."""
    with patch.dict(os.environ, {}, clear=True):
        settings = Settings(
            _env_file=None, database_url="postgresql://test:test@localhost/test",
            anthropic_api_key="test", **settings_overrides,
        )
    monkeypatch.setattr(copilot_service, "get_settings", lambda: settings)
    monkeypatch.setattr(rate_limiter, "get_settings", lambda: settings)
    limiter = rate_limiter.RateLimiter()
    registry = SimpleNamespace(execute_tool_cached=AsyncMock(return_value=game_result()))
    rag = SimpleNamespace(retrieve=MagicMock(return_value=[]))
    # Lexical-mode search is retrieve; tests keep configuring and asserting `retrieve`.
    rag.search = AsyncMock(side_effect=lambda query, top_k=None: rag.retrieve(query, top_k=top_k))
    monkeypatch.setattr(copilot_service, "get_rate_limiter", lambda: limiter)
    monkeypatch.setattr(copilot_service, "get_tool_registry", lambda: registry)
    monkeypatch.setattr(copilot_service, "get_rag_service", lambda: rag)
    monkeypatch.setattr(copilot_service, "_slots", ExecutionSlots())
    monkeypatch.setattr(
        anthropic, "AsyncAnthropic",
        MagicMock(side_effect=AssertionError("Real provider construction is forbidden")),
    )
    # Block network transports, not Client.send: TestClient also uses send for in-process ASGI.
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", AsyncMock(side_effect=AssertionError("Network forbidden")))
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", MagicMock(side_effect=AssertionError("Network forbidden")))
    service = CopilotService()
    service.client = SimpleNamespace(
        messages=SimpleNamespace(create=AsyncMock(return_value=provider_message({"decision": "allow"}))),
        close=AsyncMock(),
    )
    return service


@pytest.fixture
def service(monkeypatch):
    return offline_service(monkeypatch)


@pytest.mark.asyncio
async def test_tool_mode_executes_player_stats_tool(service) -> None:
    """Tool facts retain high confidence; policy usage is not generation usage."""
    service.tool_registry.execute_tool_cached.return_value = {
        "success": True, "cached": True,
        "data": {
            "player_id": 545361, "season": 2024, "stats_group": "hitting",
            "stats": {"homeRuns": 27, "avg": ".285", "rbi": 78},
        },
    }
    response = await service.query(CopilotRequest(
        query="What are Mike Trout's 2024 stats?", mode="tool",
        context=CopilotContext(player_id=545361, season=2024, split_type="hitting"),
    ))

    assert response.query_mode == "tool"
    assert response.status == "answered"
    assert response.confidence == "high"
    assert len(response.tools_used) == 1
    assert response.tools_used[0].tool_name == ToolType.GET_PLAYER_STAT_SPLIT.value
    assert response.tools_used[0].cached is True
    assert [citation.source_type for citation in response.citations] == ["tool"]
    assert "HR=27" in response.answer
    assert response.policy_tokens == 18
    assert response.model_info.total_tokens == 0
    service.tool_registry.execute_tool_cached.assert_awaited_once_with(
        ToolType.GET_PLAYER_STAT_SPLIT.value, player_id=545361, season=2024, split_type="hitting",
    )
    service.client.messages.create.assert_awaited_once()
    service.rag_service.retrieve.assert_not_called()


@pytest.mark.asyncio
async def test_tool_mode_without_context_returns_warning(service) -> None:
    response = await service.query(CopilotRequest(query="Show a baseball game's score", mode="tool"))

    assert response.query_mode == "tool"
    assert response.status == "clarification_required"
    assert response.reason == "missing_tool_context"
    assert response.confidence == "low"
    assert response.tools_used == []
    assert any("No matching deterministic tool" in warning for warning in response.warnings)
    service.tool_registry.execute_tool_cached.assert_not_awaited()
    service.client.messages.create.assert_awaited_once()


@pytest.mark.asyncio
async def test_rag_mode_with_mock_llm_reports_zero_generation_tokens(service) -> None:
    """Simulation is labelled and never fabricates model token usage."""
    service.mock_llm_enabled = True
    service.mock_llm_latency_ms = 0
    service.rag_service.retrieve.return_value = [document()]

    response = await service.query(CopilotRequest(query="Explain the infield fly rule", mode="rag"))

    assert response.query_mode == "rag"
    assert response.status == "answered"
    assert response.confidence == "medium"
    assert response.model_info.total_tokens == 0
    assert response.model_info.prompt_tokens == response.model_info.completion_tokens == 0
    assert response.policy_tokens == 18
    assert "mock" in response.model_info.model_name.lower()
    assert [citation.source_type for citation in response.citations] == ["document"]
    assert response.citations[0].chunk_id == "doc:rules:0"
    assert response.citations[0].retrieval_method == "lexical"
    assert "no factual answer was generated" in response.answer
    assert any("Mock LLM mode enabled" in warning for warning in response.warnings)
    service.client.messages.create.assert_awaited_once()


@pytest.mark.asyncio
async def test_hybrid_mode_with_mock_llm_combines_tool_and_docs(service) -> None:
    service.mock_llm_enabled = True
    service.mock_llm_latency_ms = 0
    service.rag_service.retrieve.return_value = [document()]

    response = await service.query(CopilotRequest(
        query="Summarize this game and add context", mode="hybrid",
        context=CopilotContext(game_pk=777428),
    ))

    assert response.query_mode == "hybrid"
    assert response.status == "answered"
    assert response.confidence == "medium"
    assert response.model_info.total_tokens == 0
    assert response.policy_tokens == 18
    assert len(response.tools_used) == 1
    assert {citation.source_type for citation in response.citations} == {"tool", "document"}
    assert "Mock synthesis" in response.answer
    service.client.messages.create.assert_awaited_once()


@pytest.mark.asyncio
async def test_mock_llm_without_evidence_abstains_without_synthesis(service) -> None:
    """No evidence now skips even mock synthesis, rather than advertising a fake answer."""
    service.mock_llm_enabled = True
    service.mock_llm_latency_ms = 0
    service._synthesize = AsyncMock(side_effect=AssertionError("Must not synthesize without evidence"))

    response = await service.query(CopilotRequest(query="Explain this baseball rule", mode="rag"))

    assert response.status == "insufficient_evidence"
    assert response.confidence == "low"
    assert response.citations == []
    assert response.model_info.total_tokens == 0
    assert not any("Mock LLM mode enabled" in warning for warning in response.warnings)
    service._synthesize.assert_not_awaited()
    service.client.messages.create.assert_awaited_once()


@pytest.mark.asyncio
async def test_rag_retries_then_recovers(service) -> None:
    """Only a transport failure, not an arbitrary RuntimeError, is retryable."""
    service.model_retries = 1
    service.model_retry_backoff_ms = 0
    service.rag_service.retrieve.return_value = [document()]
    service.client.messages.create.side_effect = [
        provider_message({"decision": "allow"}),
        anthropic.APIConnectionError(request=httpx.Request("POST", "https://provider.invalid/messages")),
        provider_message(grounded_answer("D1", text="Recovered answer")),
    ]

    response = await service.query(CopilotRequest(query="Explain the infield fly rule", mode="rag"))

    assert service.client.messages.create.await_count == 3  # Policy + two synthesis attempts.
    assert response.answer == "Recovered answer [1]"
    assert response.status == "answered"
    assert response.confidence == "medium"
    assert response.model_info.total_tokens == 18
    assert response.policy_tokens == 18
