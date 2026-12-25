"""
Tests for how the preview router fetches each club's recent form.

The shaping itself is covered in test_game_trivia; these pin down the
request window and that a failure degrades to None instead of a 5xx.
"""

from datetime import date

from app.routers.preview import _fetch_recent_form, _game_season

BREWERS = 158


class _FakeClient:
    def __init__(self, schedule=None, error=None):
        self.schedule = schedule or {"dates": []}
        self.error = error
        self.calls = []

    async def get_team_schedule(self, team_id, start_date, end_date, season):
        self.calls.append((team_id, start_date, end_date, season))

        if self.error:
            raise self.error

        return self.schedule


def _game(**overrides):
    game = {
        "gamePk": 999,
        "gameNumber": 1,
        "gameDate": "2026-06-10T23:10:00Z",
        "officialDate": "2026-06-10",
        "season": "2026",
    }
    game.update(overrides)
    return game


async def test_requests_the_thirty_days_leading_into_the_game():
    client = _FakeClient()

    form = await _fetch_recent_form(client, _game(), BREWERS, 2026)

    assert client.calls == [(BREWERS, date(2026, 5, 11), date(2026, 6, 10), 2026)]
    assert form == {"team_id": BREWERS, "games": []}


async def test_returns_none_when_the_schedule_request_fails():
    client = _FakeClient(error=RuntimeError("upstream down"))

    assert await _fetch_recent_form(client, _game(), BREWERS, 2026) is None


async def test_returns_none_without_an_official_date():
    client = _FakeClient()

    form = await _fetch_recent_form(client, _game(officialDate=None), BREWERS, 2026)

    assert form is None
    assert client.calls == []


def test_uses_the_games_own_season_over_the_query_default():
    assert _game_season(_game(season="2025"), 2026) == 2025


def test_falls_back_to_the_query_season_when_the_game_has_none():
    assert _game_season(_game(season=None), 2026) == 2026
