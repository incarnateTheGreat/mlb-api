"""
Tests for the season-long division race (service shaping and /standings/race).
"""

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.division_race import build_division_race, fetch_division_race
from app.services.memory_cache import _division_race_cache
from app.services.mlb_client import get_mlb_client

RAYS = 139
YANKEES = 147
TIGERS = 116


def _team(team_id, abbreviation, team_name):
    return {
        "id": team_id,
        "name": f"Club {abbreviation}",
        "teamName": team_name,
        "abbreviation": abbreviation,
    }


def _record(division_id=201):
    return {
        "division": {"id": division_id, "name": "American League East", "nameShort": "AL East"},
        "teamRecords": [
            {"team": _team(RAYS, "TB", "Rays")},
            {"team": _team(YANKEES, "NYY", "Yankees")},
        ],
    }


def _game(game_pk, official_date, away_id, home_id, away_wins, state="Final"):
    away = {"team": {"id": away_id}}
    home = {"team": {"id": home_id}}

    if away_wins is not None:
        away["isWinner"] = away_wins
        home["isWinner"] = not away_wins

    return {
        "gamePk": game_pk,
        "officialDate": official_date,
        "status": {"abstractGameState": state},
        "teams": {"away": away, "home": home},
    }


def _schedule(*games):
    by_date: dict[str, list] = {}

    for game in games:
        by_date.setdefault(game["officialDate"], []).append(game)

    return {"dates": [{"date": day, "games": items} for day, items in sorted(by_date.items())]}


def _points(race, team_id):
    team = next(team for team in race["teams"] if team["team_id"] == team_id)

    return [(point["date"], point["wins"], point["losses"]) for point in team["points"]]


class TestBuildDivisionRace:
    def test_running_record_per_club_in_standings_order(self):
        schedule = _schedule(
            _game(1, "2026-03-26", RAYS, YANKEES, away_wins=True),
            _game(2, "2026-03-27", RAYS, YANKEES, away_wins=False),
            _game(3, "2026-03-28", TIGERS, RAYS, away_wins=False),
        )

        race = build_division_race(_record(), schedule, 2026)

        assert race["season"] == 2026
        assert race["division"] == {"id": 201, "name": "American League East", "short_name": "AL East"}
        assert race["through"] == "2026-03-28"
        assert [team["team_id"] for team in race["teams"]] == [RAYS, YANKEES]
        assert _points(race, RAYS) == [
            ("2026-03-26", 1, 0),
            ("2026-03-27", 1, 1),
            ("2026-03-28", 2, 1),
        ]
        assert _points(race, YANKEES) == [("2026-03-26", 0, 1), ("2026-03-27", 1, 1)]

    def test_carries_team_labels_and_final_record(self):
        schedule = _schedule(_game(1, "2026-03-26", RAYS, YANKEES, away_wins=True))

        race = build_division_race(_record(), schedule, 2026)
        rays = race["teams"][0]

        assert rays["name"] == "Club TB"
        assert rays["team_name"] == "Rays"
        assert rays["abbreviation"] == "TB"
        assert (rays["wins"], rays["losses"]) == (1, 0)

    def test_doubleheader_is_one_end_of_day_point(self):
        schedule = _schedule(
            _game(1, "2026-05-02", RAYS, TIGERS, away_wins=True),
            _game(2, "2026-05-02", RAYS, TIGERS, away_wins=False),
        )

        race = build_division_race(_record(), schedule, 2026)

        assert _points(race, RAYS) == [("2026-05-02", 1, 1)]

    def test_resumed_game_counts_once_on_the_day_it_finished(self):
        started = _game(7, "2026-06-01", RAYS, TIGERS, away_wins=None, state="Live")
        finished = _game(7, "2026-06-02", RAYS, TIGERS, away_wins=True)

        race = build_division_race(_record(), _schedule(started, finished), 2026)

        assert _points(race, RAYS) == [("2026-06-02", 1, 0)]

    def test_skips_postponed_cancelled_and_unfinished_games(self):
        schedule = _schedule(
            _game(1, "2026-04-01", RAYS, TIGERS, away_wins=None),
            _game(2, "2026-04-02", RAYS, TIGERS, away_wins=True, state="Live"),
            _game(3, "2026-04-03", RAYS, TIGERS, away_wins=None, state="Preview"),
        )

        race = build_division_race(_record(), schedule, 2026)

        assert _points(race, RAYS) == []
        assert race["through"] is None

    def test_ignores_games_between_clubs_outside_the_division(self):
        schedule = _schedule(_game(1, "2026-04-01", TIGERS, 118, away_wins=True))

        race = build_division_race(_record(), schedule, 2026)

        assert all(team["points"] == [] for team in race["teams"])
        assert race["through"] is None


class _FakeClient:
    def __init__(self, standings=None, schedule=None, error=None):
        self.standings = standings if standings is not None else {"records": [_record()]}
        self.schedule = schedule or _schedule(_game(1, "2026-03-26", RAYS, YANKEES, away_wins=True))
        self.error = error
        self.calls = []

    async def get_division_records(self, year):
        self.calls.append(("standings", year))

        if self.error:
            raise self.error

        return self.standings

    async def get_season_results(self, season, team_ids):
        self.calls.append(("schedule", season, team_ids))

        return self.schedule


@pytest.fixture(autouse=True)
def _clear_race_cache():
    _division_race_cache.clear()
    yield
    _division_race_cache.clear()


class TestFetchDivisionRace:
    async def test_requests_the_division_clubs_in_one_schedule_call(self):
        client = _FakeClient()

        race = await fetch_division_race(client, 2026, 201)

        assert client.calls == [("standings", 2026), ("schedule", 2026, [RAYS, YANKEES])]
        assert race["division"]["id"] == 201

    async def test_caches_per_season_and_division(self):
        client = _FakeClient()

        await fetch_division_race(client, 2026, 201)
        await fetch_division_race(client, 2026, 201)

        assert len(client.calls) == 2

    async def test_unknown_division_is_none_and_not_cached(self):
        client = _FakeClient()

        assert await fetch_division_race(client, 2026, 999) is None
        assert await fetch_division_race(client, 2026, 999) is None
        assert client.calls == [("standings", 2026), ("standings", 2026)]


@pytest.fixture
def api():
    previous = app.dependency_overrides.copy()
    holder = {"client": _FakeClient()}
    app.dependency_overrides[get_mlb_client] = lambda: holder["client"]
    client = TestClient(app)

    yield client, holder

    client.close()
    app.dependency_overrides.clear()
    app.dependency_overrides.update(previous)


class TestDivisionRaceRoute:
    def test_returns_the_race(self, api):
        client, _ = api

        response = client.get("/standings/race", params={"year": 2026, "division_id": 201})

        assert response.status_code == 200
        body = response.json()
        assert body["division"]["short_name"] == "AL East"
        assert body["teams"][0]["points"] == [{"date": "2026-03-26", "wins": 1, "losses": 0}]

    def test_unknown_division_is_404(self, api):
        client, _ = api

        response = client.get("/standings/race", params={"year": 2026, "division_id": 999})

        assert response.status_code == 404

    def test_upstream_failure_is_502(self, api):
        client, holder = api
        holder["client"] = _FakeClient(error=RuntimeError("upstream down"))

        response = client.get("/standings/race", params={"year": 2026, "division_id": 201})

        assert response.status_code == 502
        assert "upstream down" not in response.text

    @pytest.mark.parametrize("params", [{}, {"division_id": 0}, {"division_id": 201, "year": 1800}])
    def test_rejects_invalid_params(self, api, params):
        client, holder = api

        response = client.get("/standings/race", params=params)

        assert response.status_code == 422
        assert holder["client"].calls == []
