"""The preview's upstream lookups are cached: a warm request makes no MLB calls."""

from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import memory_cache
from app.services.mlb_client import MLBStatsClient


def _side(team_id: int, name: str, pitcher_id: int, batter_id: int) -> dict:
    return {
        "team": {"id": team_id, "name": name},
        "probablePitcher": {"id": pitcher_id, "fullName": f"P{pitcher_id}", "pitchHand": {"code": "R"}},
        "batter": {"id": batter_id, "fullName": f"B{batter_id}", "primaryPosition": {"abbreviation": "CF"}},
    }


AWAY, HOME = _side(1, "Away", 10, 100), _side(2, "Home", 20, 200)
GAME_SCHEDULE = {
    "dates": [{"games": [{
        "status": {"detailedState": "Scheduled"},
        "gameDate": "2026-09-01T23:05:00Z",
        "teams": {side: {"team": data["team"], "probablePitcher": data["probablePitcher"]}
                  for side, data in (("away", AWAY), ("home", HOME))},
        "lineups": {"awayPlayers": [AWAY["batter"]], "homePlayers": [HOME["batter"]]},
    }]}],
}


async def fake_get(endpoint: str, params: dict | None = None) -> dict:
    if endpoint == "/schedule" and (params or {}).get("gamePk"):
        return GAME_SCHEDULE
    return {}


@pytest.fixture(autouse=True)
def empty_caches():
    for cache in memory_cache._REGIONS.values():
        cache.clear()
    memory_cache.reset_cache_counters()
    yield
    for cache in memory_cache._REGIONS.values():
        cache.clear()


def test_warm_preview_makes_no_upstream_calls():
    upstream = AsyncMock(side_effect=fake_get)
    with patch.object(MLBStatsClient, "_get", new=upstream):
        client = TestClient(app)
        first = client.get("/games/1/preview", params={"season": 2026})
        cold_calls = upstream.await_count
        second = client.get("/games/1/preview", params={"season": 2026})

    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    assert cold_calls > 0
    assert upstream.await_count == cold_calls
    called = {call.args[0] for call in upstream.await_args_list}
    assert "/standings" in called
    assert "/schedule" in called
    assert memory_cache.get_cache_stats()["schedule"]["hits"] >= 1


def _settings(**overrides):
    from app.config import get_settings
    return get_settings().model_copy(update=overrides)


def test_cache_health_reports_counts_only_locally(monkeypatch):
    monkeypatch.setattr("app.main.get_settings", lambda: _settings(railway_environment=None))
    body = TestClient(app).get("/health/cache").json()

    player = body["caches"]["player"]
    assert set(player) == {"size", "maxsize", "ttl", "hits", "misses", "coalesced", "errors", "hit_rate"}


@pytest.mark.parametrize("enabled, status", [(False, 404), (True, 200)])
def test_cache_health_on_railway_requires_opt_in(monkeypatch, enabled, status):
    monkeypatch.setattr(
        "app.main.get_settings",
        lambda: _settings(railway_environment="production", cache_stats_enabled=enabled),
    )
    assert TestClient(app).get("/health/cache").status_code == status
