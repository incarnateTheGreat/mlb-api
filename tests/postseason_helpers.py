"""Synthetic source builders for offline tests (not historical parity expectations)."""

from datetime import datetime, timezone

NOW = datetime(2026, 12, 12, 12, tzinfo=timezone.utc)


def raw_game(id=1, *, number=1, home=111, away=134, home_score=3, away_score=0,
             round="W", league=None, status="Final", detail=None):
    prefix = f"{league} " if league else ""
    return {
        "gamePk": id, "seriesGameNumber": number, "officialDate": "2026-10-01",
        "gameType": round, "seriesDescription": f"{prefix}Series",
        "status": {"abstractGameState": status, "detailedState": detail or status},
        "teams": {
            "home": {"team": {"id": home, "name": f"Team {home}"}, "score": home_score},
            "away": {"team": {"id": away, "name": f"Team {away}"}, "score": away_score},
        },
    }


def raw_series(games, round="W", id="source-1"):
    return {"series": {"id": id, "gameType": round}, "games": games}


def world_payload(wins=4):
    return {"series": [raw_series([raw_game(i + 1, number=i + 1) for i in range(wins)])]}


def completed_payload(year=2000):
    """Complete synthetic 8-team/12-team playoffs, for orchestration/cache tests."""
    groups = []
    game_id = 0

    def add(round, league, home, away, wins):
        nonlocal game_id
        games = []
        for number in range(1, wins + 1):
            game_id += 1
            games.append(raw_game(game_id, number=number, home=home, away=away, round=round, league=league))
        groups.append(raw_series(games, round, f"{round}-{league}-{home}"))

    for league, offset in [("AL", 0), ("NL", 100)]:
        if year >= 2022:
            add("F", league, offset + 3, offset + 6, 2)
            add("F", league, offset + 4, offset + 5, 2)
        add("D", league, offset + 1, offset + 4, 3)
        add("D", league, offset + 2, offset + 3, 3)
        add("L", league, offset + 1, offset + 2, 4)
    add("W", None, 1, 101, 4)
    return {"series": groups}


class FakeClient:
    def __init__(self, series=None, standings=None):
        self.series = {"series": []} if series is None else series
        self.standings = {"records": []} if standings is None else standings
        self.calls = []

    async def get_postseason_series(self, year):
        self.calls.append(("series", year))
        if isinstance(self.series, BaseException):
            raise self.series
        return self.series

    async def get_regular_season_standings(self, year):
        self.calls.append(("standings", year))
        if isinstance(self.standings, BaseException):
            raise self.standings
        return self.standings
