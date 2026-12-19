"""
Tests for a batter's season hot/cold zones.

Run with: pytest tests/test_hot_cold_zones.py -v
"""

import pytest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.main import app
from app.services.memory_cache import _player_cache
from app.services.mlb_client import MLBStatsClient


def zones_for(name: str, temp: str) -> dict:
    return {
        "stat": {
            "name": name,
            "zones": [
                {"zone": "01", "color": "rgba(214, 41, 52, .55)", "temp": temp, "value": ".368"},
                {"zone": "09", "color": "rgba(6, 90, 238, .55)", "temp": "cold", "value": ".125"},
                {"zone": "14", "color": "rgba(6, 90, 238, .55)", "temp": "cold", "value": ".121"},
            ],
        }
    }


HOT_COLD_RESPONSE = {
    "stats": [
        {
            "type": {"displayName": "hotColdZones"},
            "splits": [
                zones_for("onBasePlusSlugging", "warm"),
                zones_for("battingAverage", "hot"),
            ],
        }
    ]
}


@pytest.fixture(autouse=True)
def clear_player_cache():
    """get_hot_cold_zones memoizes by player and season; keep tests independent."""
    _player_cache.clear()
    yield
    _player_cache.clear()


async def fetch_zones(response: dict) -> tuple[list[dict], AsyncMock]:
    client = MLBStatsClient()
    get = AsyncMock(return_value=response)

    with patch.object(MLBStatsClient, "_get", new=get):
        return await client.get_hot_cold_zones(592450, 2025), get


class TestGetHotColdZones:
    @pytest.mark.asyncio
    async def test_returns_batting_average_zones_as_integers(self):
        zones, get = await fetch_zones(HOT_COLD_RESPONSE)

        assert zones == [
            {"zone": 1, "temp": "hot", "value": ".368"},
            {"zone": 9, "temp": "cold", "value": ".125"},
            {"zone": 14, "temp": "cold", "value": ".121"},
        ]
        get.assert_awaited_once_with(
            "/people/592450/stats",
            params={"stats": "hotColdZones", "group": "hitting", "season": 2025},
        )

    @pytest.mark.asyncio
    async def test_missing_data_returns_empty_list(self):
        zones, _ = await fetch_zones({"stats": []})

        assert zones == []

    @pytest.mark.asyncio
    async def test_second_call_is_served_from_cache(self):
        client = MLBStatsClient()
        get = AsyncMock(return_value=HOT_COLD_RESPONSE)

        with patch.object(MLBStatsClient, "_get", new=get):
            await client.get_hot_cold_zones(592450, 2025)
            await client.get_hot_cold_zones(592450, 2025)

        get.assert_awaited_once()


class TestHotColdZonesEndpoint:
    def test_returns_zones_for_season(self):
        with patch.object(
            MLBStatsClient, "_get", new=AsyncMock(return_value=HOT_COLD_RESPONSE)
        ):
            response = TestClient(app).get(
                "/players/592450/hot-cold-zones", params={"season": 2025}
            )

        assert response.status_code == 200
        body = response.json()
        assert body["player_id"] == 592450
        assert body["season"] == 2025
        assert body["stat"] == "battingAverage"
        assert body["zones"][0] == {"zone": 1, "temp": "hot", "value": ".368"}

    def test_season_is_required(self):
        response = TestClient(app).get("/players/592450/hot-cold-zones")

        assert response.status_code == 422

    def test_upstream_failure_is_502_without_details(self):
        with patch.object(
            MLBStatsClient,
            "_get",
            new=AsyncMock(side_effect=RuntimeError("secret upstream detail")),
        ):
            response = TestClient(app).get(
                "/players/592450/hot-cold-zones", params={"season": 2025}
            )

        assert response.status_code == 502
        assert "secret" not in response.text
