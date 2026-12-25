"""
Tests for win probability shaping and GET /games/{id}/win-probability.

Payload fragments follow the trimmed upstream shape from
/game/823493/winProbability (Rays at Yankees, Sep 24 2026).
"""

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.memory_cache import (
    _win_probability_final_cache,
    _win_probability_live_cache,
    clear_win_probability_cache,
)
from app.services.mlb_client import get_mlb_client
from app.services.win_probability import summarize_win_probability


def _play(index, home, added, inning=1, half="top", scoring=False, complete=None, away_score=0, home_score=0):
    about = {
        "atBatIndex": index,
        "halfInning": half,
        "inning": inning,
        "isScoringPlay": scoring,
    }

    if complete is not None:
        about["isComplete"] = complete

    return {
        "result": {
            "event": "Single",
            "description": f"Play {index}.",
            "awayScore": away_score,
            "homeScore": home_score,
        },
        "about": about,
        "homeTeamWinProbability": home,
        "homeTeamWinProbabilityAdded": added,
        "atBatIndex": index,
    }


class TestSummarizeWinProbability:
    def test_one_point_per_play_with_the_swing_and_score(self):
        points = summarize_win_probability([
            _play(0, 52.2, 2.200000000000003),
            _play(1, 85.3, 33.10000000000001, inning=8, half="bottom", scoring=True, away_score=4, home_score=6),
        ])

        assert points == [
            {
                "at_bat_index": 0,
                "inning": 1,
                "half": "top",
                "home_win_probability": 52.2,
                "home_win_probability_added": 2.2,
                "event": "Single",
                "description": "Play 0.",
                "away_score": 0,
                "home_score": 0,
                "is_scoring_play": False,
            },
            {
                "at_bat_index": 1,
                "inning": 8,
                "half": "bottom",
                "home_win_probability": 85.3,
                "home_win_probability_added": 33.1,
                "event": "Single",
                "description": "Play 1.",
                "away_score": 4,
                "home_score": 6,
                "is_scoring_play": True,
            },
        ]

    def test_drops_a_play_still_in_progress(self):
        points = summarize_win_probability([
            _play(0, 52.2, 2.2, complete=True),
            _play(1, 60.0, 7.8, complete=False),
        ])

        assert [point["at_bat_index"] for point in points] == [0]

    def test_skips_plays_without_a_probability(self):
        points = summarize_win_probability([_play(0, None, None), _play(1, 48.0, -2.0)])

        assert [point["at_bat_index"] for point in points] == [1]

    def test_orders_plays_by_at_bat(self):
        points = summarize_win_probability([_play(1, 48.0, -2.0), _play(0, 50.0, 0.0)])

        assert [point["at_bat_index"] for point in points] == [0, 1]

    def test_empty_before_first_pitch(self):
        assert summarize_win_probability([]) == []


class _FakeClient:
    def __init__(self, plays=None, error=None, state="I", state_error=None):
        self.plays = plays if plays is not None else [_play(0, 52.2, 2.2)]
        self.error = error
        self.state = state
        self.state_error = state_error
        self.calls = []

    async def get_win_probability(self, game_id):
        self.calls.append(game_id)

        if self.error:
            raise self.error

        return self.plays

    async def get_coded_game_state(self, game_id):
        if self.state_error:
            raise self.state_error

        return self.state


@pytest.fixture
def api():
    previous = app.dependency_overrides.copy()
    holder = {"client": _FakeClient()}
    app.dependency_overrides[get_mlb_client] = lambda: holder["client"]
    clear_win_probability_cache()
    client = TestClient(app)

    yield client, holder

    client.close()
    clear_win_probability_cache()
    app.dependency_overrides.clear()
    app.dependency_overrides.update(previous)


class TestWinProbabilityRoute:
    def test_returns_the_plays(self, api):
        client, holder = api

        response = client.get("/games/823493/win-probability")

        assert response.status_code == 200
        body = response.json()
        assert body["game_id"] == 823493
        assert body["plays"][0]["home_win_probability"] == 52.2
        assert holder["client"].calls == [823493]

    def test_upstream_failure_is_502_without_leaking_detail(self, api):
        client, holder = api
        holder["client"] = _FakeClient(error=RuntimeError("upstream secret"))

        response = client.get("/games/823493/win-probability")

        assert response.status_code == 502
        assert "upstream secret" not in response.text

    def test_rejects_a_non_positive_game_id(self, api):
        client, holder = api

        response = client.get("/games/0/win-probability")

        assert response.status_code == 422
        assert holder["client"].calls == []


class TestWinProbabilityCache:
    def test_a_live_game_is_served_from_cache_within_a_play(self, api):
        client, holder = api

        first = client.get("/games/823493/win-probability")
        second = client.get("/games/823493/win-probability")

        assert first.json() == second.json()
        assert holder["client"].calls == [823493]
        assert 823493 in _win_probability_live_cache
        assert 823493 not in _win_probability_final_cache

    def test_a_final_game_is_kept_in_the_long_lived_tier(self, api):
        client, holder = api
        holder["client"] = _FakeClient(state="F")

        client.get("/games/823493/win-probability")

        assert 823493 in _win_probability_final_cache
        assert 823493 not in _win_probability_live_cache

    def test_a_final_game_without_plays_is_not_kept_for_hours(self, api):
        # Postponed and cancelled games can read as final with no plays.
        client, holder = api
        holder["client"] = _FakeClient(plays=[], state="F")

        client.get("/games/823493/win-probability")

        assert 823493 not in _win_probability_final_cache
        assert 823493 in _win_probability_live_cache

    def test_a_failed_status_lookup_still_returns_the_plays(self, api):
        client, holder = api
        holder["client"] = _FakeClient(state_error=RuntimeError("status down"))

        response = client.get("/games/823493/win-probability")

        assert response.status_code == 200
        assert len(response.json()["plays"]) == 1
        assert 823493 in _win_probability_live_cache

    def test_an_upstream_failure_is_not_cached(self, api):
        client, holder = api
        holder["client"] = _FakeClient(error=RuntimeError("upstream down"))

        client.get("/games/823493/win-probability")

        holder["client"] = _FakeClient()
        response = client.get("/games/823493/win-probability")

        assert response.status_code == 200
        assert holder["client"].calls == [823493]
