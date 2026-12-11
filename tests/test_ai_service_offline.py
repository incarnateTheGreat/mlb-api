"""AI content service and /games/{id}/summary run offline against a fake provider."""

import inspect
import json
import os
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import anthropic
import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.database import get_db
from app.main import app
from app.models.analysis import AIGenerationMetadata
from app.models.game import GameBoxscore, GameSummary, TopPerformer
from app.routers import games, players
from app.services import ai_service as ai_module
from app.services.ai_service import AIService, get_ai_service
from app.services.llm_gateway import LLMUnavailable
from app.services.mlb_client import get_mlb_client
from tests.test_copilot_service import provider_message

SECRET = "provider-error-body-sentinel"


def offline_ai_service(monkeypatch, **overrides) -> tuple[AIService, SimpleNamespace]:
    with patch.dict(os.environ, {}, clear=True):
        settings = Settings(
            _env_file=None, database_url="postgresql://test:test@localhost/test",
            anthropic_api_key="test", copilot_model_retries=0, **overrides,
        )
    monkeypatch.setattr(ai_module, "get_settings", lambda: settings)
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    client = SimpleNamespace(
        messages=SimpleNamespace(create=AsyncMock(return_value=provider_message("Report text."))),
        close=AsyncMock(),
    )
    monkeypatch.setattr(anthropic, "AsyncAnthropic", MagicMock(return_value=client))
    return AIService(), client


@pytest.mark.asyncio
async def test_generation_is_async_and_reports_real_token_split(monkeypatch):
    service, client = offline_ai_service(monkeypatch)
    client.messages.create.return_value = provider_message("Report text.", input_tokens=30, output_tokens=7)

    report, metadata = await service.generate_scouting_report("A Player", 1, batting_stats={"avg": ".300"})

    assert report == "Report text."
    assert (metadata.tokens_input, metadata.tokens_output, metadata.tokens_used) == (30, 7, 37)
    kwargs = client.messages.create.await_args.kwargs
    assert "system" not in kwargs
    # The fake accepts anything, so check the call against the installed SDK's real
    # signature: anthropic 2.x dropped `temperature` and production crashed on it.
    real_create = anthropic.resources.messages.AsyncMessages.create
    inspect.signature(real_create).bind(None, **kwargs)
    client.close.assert_awaited_once()  # No transport outlives the call.
    assert anthropic.AsyncAnthropic.call_args.kwargs["max_retries"] == 0


@pytest.mark.asyncio
async def test_provider_error_text_never_reaches_callers(monkeypatch):
    service, client = offline_ai_service(monkeypatch)
    response = httpx.Response(400, request=httpx.Request("POST", "https://example.invalid"))
    client.messages.create.side_effect = anthropic.BadRequestError(SECRET, response=response, body={"e": SECRET})

    with pytest.raises(LLMUnavailable) as error:
        await service.generate_scouting_report("A Player", 1)

    assert error.value.code == "generation_failed"
    assert SECRET not in str(error.value)
    client.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_truncated_output_is_rejected_instead_of_cached_empty(monkeypatch):
    service, client = offline_ai_service(monkeypatch)
    client.messages.create.return_value = provider_message('{"headline": "Cut', stop_reason="max_tokens")
    with pytest.raises(LLMUnavailable, match="truncated_output"):
        await service.generate_scouting_report("A Player", 1)


@pytest.mark.asyncio
async def test_unverified_tls_is_refused_before_client_construction(monkeypatch):
    service, _ = offline_ai_service(monkeypatch, anthropic_ssl_verify=False)
    with pytest.raises(LLMUnavailable, match="secure_transport_required"):
        await service.generate_scouting_report("A Player", 1)
    anthropic.AsyncAnthropic.assert_not_called()


def _boxscore() -> GameBoxscore:
    team = lambda i, n, a: {"team": {"id": i, "name": n, "abbreviation": a}, "runs": i, "hits": 5, "errors": 0}
    return GameBoxscore(
        game_id=1, game_date=datetime(2024, 6, 1),
        status={"abstract_state": "Final", "detailed_state": "Final", "status_code": "F"},
        home=team(2, "Home Club", "HOM"), away=team(1, "Away Club", "AWY"),
    )


@pytest.fixture
def summary_api(monkeypatch):
    boxscore = _boxscore()
    summary = GameSummary(**boxscore.model_dump(exclude={"winning_pitcher", "losing_pitcher", "save_pitcher",
                                                          "top_performers", "inning_scores"}),
                          headline="Home Club wins", summary="Recap.")
    ai = SimpleNamespace(generate_game_summary=AsyncMock(return_value=(summary, AIGenerationMetadata(
        model="m", tokens_used=37, tokens_input=30, tokens_output=7, generation_time_ms=5, cached=False,
    ))))
    stored = {}

    async def cached(db, game_id):
        return stored.get(game_id)

    async def store(db, game_id, data, ttl_seconds):
        stored[game_id] = data
        store.ttl = ttl_seconds

    log = AsyncMock()
    monkeypatch.setattr(games, "get_cached_game_summary", cached)
    monkeypatch.setattr(games, "cache_game_summary", store)
    monkeypatch.setattr(games, "CacheService", lambda db: SimpleNamespace(log_ai_generation=log))
    monkeypatch.setattr(games, "_recent_regenerations", games.TTLCache(maxsize=8, ttl=60))

    async def no_db():
        yield None

    app.dependency_overrides.update({
        get_db: no_db,
        get_mlb_client: lambda: SimpleNamespace(get_game_boxscore=AsyncMock(return_value=boxscore)),
        get_ai_service: lambda: ai,
    })
    try:
        yield TestClient(app), ai, store, log
    finally:
        app.dependency_overrides.clear()


def test_final_summary_is_cached_long_with_real_tokens(summary_api):
    client, ai, store, log = summary_api
    assert client.get("/games/1/summary").json()["cached"] is False
    assert client.get("/games/1/summary").json()["cached"] is True

    ai.generate_game_summary.assert_awaited_once()
    assert store.ttl == games.FINAL_SUMMARY_TTL_SECONDS
    assert (log.await_args.kwargs["tokens_input"], log.await_args.kwargs["tokens_output"]) == (30, 7)


def test_regenerate_is_honored_once_per_cooldown(summary_api):
    client, ai, _, _ = summary_api
    client.get("/games/1/summary")
    assert client.get("/games/1/summary?regenerate=true").json()["cached"] is False
    assert client.get("/games/1/summary?regenerate=true").json()["cached"] is True

    assert ai.generate_game_summary.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("pick, expected_id", [
    ({"player_id": "vguerrero", "player_name": "vladimir guerrero jr.", "stat_line": "made up"}, 665489),
    ({"player_id": 1, "player_name": "Not In Boxscore"}, None),
    ("Vladimir Guerrero Jr.", None),
])
async def test_player_of_the_game_comes_from_the_boxscore(monkeypatch, pick, expected_id):
    service, client = offline_ai_service(monkeypatch)
    client.messages.create.return_value = provider_message(json.dumps(
        {"headline": "H", "summary": "S", "key_moments": [], "player_of_the_game": pick}))
    boxscore = _boxscore()
    real = TopPerformer(player_id=665489, player_name="Vladimir Guerrero Jr.", position="1B", stat_line="2-4, HR")
    boxscore.top_performers = [real]

    summary, _ = await service.generate_game_summary(boxscore)

    if expected_id is None:
        assert summary.player_of_the_game is None
    else:
        assert summary.player_of_the_game == real  # ID and stat line from data, not the model


def test_unexpected_summary_error_text_is_not_leaked(summary_api):
    client, ai, _, _ = summary_api
    ai.generate_game_summary.side_effect = ValueError(SECRET)

    response = client.get("/games/1/summary")

    assert response.status_code == 500
    assert response.json()["detail"] == "Failed to generate summary: generation_failed"
    assert SECRET not in response.text


def test_llm_unavailable_maps_to_503_with_safe_code(summary_api):
    client, ai, _, _ = summary_api
    ai.generate_game_summary.side_effect = LLMUnavailable("truncated_output")

    response = client.get("/games/1/summary")

    assert response.status_code == 503
    assert response.json()["detail"] == "Failed to generate summary: truncated_output"


@pytest.fixture
def scouting_api(monkeypatch):
    metadata = AIGenerationMetadata(model="m", tokens_used=37, tokens_input=30, tokens_output=7,
                                    generation_time_ms=5, cached=False)
    ai = SimpleNamespace(generate_scouting_report=AsyncMock(return_value=("Report text.", metadata)))
    mlb = SimpleNamespace(get_player=AsyncMock(return_value=SimpleNamespace(full_name="A Player")),
                          get_player_stats=AsyncMock(return_value={"avg": ".300"}))
    stored = {}

    async def cached(db, cache_type, key):
        # A copy, like a fresh database read: a hit must not alter what is stored.
        return json.loads(json.dumps(stored[(cache_type, key)])) if (cache_type, key) in stored else None

    async def store(db, cache_type, key, data, ttl_seconds):
        stored[(cache_type, key)] = json.loads(json.dumps(data))
        store.ttl = ttl_seconds

    monkeypatch.setattr(players, "get_cached_data", cached)
    monkeypatch.setattr(players, "cache_data", store)
    monkeypatch.setattr(players, "_recent_regenerations", players.TTLCache(maxsize=8, ttl=60))

    async def no_db():
        yield None

    app.dependency_overrides.update({
        get_db: no_db, get_mlb_client: lambda: mlb, get_ai_service: lambda: ai,
    })
    try:
        yield TestClient(app), ai, mlb, stored, store
    finally:
        app.dependency_overrides.clear()


def test_scouting_report_is_saved_and_reused_without_calling_the_ai(scouting_api):
    client, ai, mlb, stored, store = scouting_api
    first = client.get("/players/1/scouting-report?season=2025").json()
    second = client.get("/players/1/scouting-report?season=2025").json()

    assert first["metadata"]["cached"] is False
    assert second["metadata"]["cached"] is True
    assert second["scouting_report"] == first["scouting_report"] == "Report text."
    ai.generate_scouting_report.assert_awaited_once()
    mlb.get_player.assert_awaited_once()  # A saved report needs no MLB lookup either.
    assert store.ttl == players.SCOUTING_REPORT_TTL_SECONDS
    assert stored[("scouting_report", "1:2025")]["metadata"]["cached"] is False


def test_each_season_has_its_own_scouting_report(scouting_api):
    client, ai, _, _, _ = scouting_api
    client.get("/players/1/scouting-report?season=2024")
    client.get("/players/1/scouting-report?season=2025")
    assert ai.generate_scouting_report.await_count == 2


def test_scouting_regenerate_is_honored_once_per_cooldown(scouting_api):
    client, ai, _, _, _ = scouting_api
    client.get("/players/1/scouting-report")
    assert client.get("/players/1/scouting-report?regenerate=true").json()["metadata"]["cached"] is False
    assert client.get("/players/1/scouting-report?regenerate=true").json()["metadata"]["cached"] is True
    assert ai.generate_scouting_report.await_count == 2


def test_scouting_report_is_returned_when_saving_fails(scouting_api, monkeypatch):
    client, ai, _, stored, _ = scouting_api

    async def broken(*args):
        raise ConnectionError("database down")

    monkeypatch.setattr(players, "cache_data", broken)
    response = client.get("/players/1/scouting-report")

    assert response.status_code == 200
    assert response.json()["scouting_report"] == "Report text."
    assert stored == {}


def test_failed_scouting_generation_is_not_saved(scouting_api):
    client, ai, _, stored, _ = scouting_api
    ai.generate_scouting_report.side_effect = LLMUnavailable("truncated_output")

    assert client.get("/players/1/scouting-report").status_code == 500
    assert stored == {}


MATCHUP_TEXT = json.dumps({"advantage": "batter", "analysis": "Narrated.", "key_factors": ["a"],
                           "prediction": "Hit."})


def _matchup(service, facts="Facts v1", at_bats=10):
    return service.generate_matchup_analysis(
        batter_name="B", batter_id=1, batter_stats={}, pitcher_name="P", pitcher_id=2,
        pitcher_stats={}, historical_matchup={"at_bats": at_bats}, matchup_facts=facts,
        computed_confidence=0.4,
    )


@pytest.fixture
def matchup_service(monkeypatch):
    monkeypatch.setattr(ai_module, "_matchup_texts", ai_module.TTLCache(maxsize=8, ttl=60))
    service, client = offline_ai_service(monkeypatch)
    client.messages.create.return_value = provider_message(MATCHUP_TEXT, input_tokens=30, output_tokens=7)
    return service, client


@pytest.mark.asyncio
async def test_matchup_text_is_reused_while_the_facts_are_unchanged(matchup_service):
    service, client = matchup_service
    first, first_meta = await _matchup(service)
    second, second_meta = await _matchup(service)

    assert client.messages.create.await_count == 1
    assert second.analysis == first.analysis == "Narrated."
    assert (first_meta.cached, first_meta.tokens_used) == (False, 37)
    assert (second_meta.cached, second_meta.tokens_used) == (True, 0)


@pytest.mark.asyncio
async def test_changed_matchup_facts_get_new_text(matchup_service):
    service, client = matchup_service
    await _matchup(service, facts="Facts v1")
    await _matchup(service, facts="Facts v2")
    assert client.messages.create.await_count == 2


@pytest.mark.asyncio
async def test_matchup_numbers_always_come_from_current_data(matchup_service):
    service, _ = matchup_service
    await _matchup(service, at_bats=10)
    reused, meta = await _matchup(service, at_bats=12)
    assert meta.cached is True
    assert reused.career_at_bats == 12
    assert reused.confidence == 0.4


@pytest.mark.asyncio
async def test_unparseable_matchup_output_is_not_reused(matchup_service):
    service, client = matchup_service
    client.messages.create.return_value = provider_message("not json")
    await _matchup(service)
    await _matchup(service)
    assert client.messages.create.await_count == 2
