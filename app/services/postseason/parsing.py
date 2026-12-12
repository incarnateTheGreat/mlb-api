"""Narrow, tolerant upstream readers; never use Python truthiness for JS numbers."""

import math
import re
from typing import Any

from app.models.postseason import PostseasonGame, PostseasonTeam


class InvalidPostseasonPayload(ValueError):
    """An expected upstream shape is missing, not a response-model failure."""


def record(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def integer(value: Any, minimum: int = 0) -> int | None:
    # JSON numbers may be floats (1.0), but booleans are never JS numbers.
    if type(value) not in (int, float):
        return None
    if isinstance(value, float) and (not math.isfinite(value) or not value.is_integer()):
        return None
    return int(value) if value >= minimum else None


def parse_team(value: Any) -> PostseasonTeam | None:
    team = record(value)
    team_id = integer(team.get("id"), 1)
    name = text(team.get("name"))
    if team_id is None or not name:
        return None
    return PostseasonTeam(id=team_id, name=name)


def parse_game(value: Any) -> PostseasonGame | None:
    game = record(value)
    game_id = integer(game.get("gamePk"), 1)
    if game_id is None:
        return None
    status = record(game.get("status"))
    detail = text(status.get("detailedState")) or text(status.get("abstractGameState")) or "Status unavailable"
    excluded = bool(re.search(r"postpon|suspend|cancel|not necessary|forfeit", detail, re.I))
    final = not excluded and status.get("abstractGameState") == "Final"
    teams = record(game.get("teams"))
    home, away = record(teams.get("home")), record(teams.get("away"))
    home_team, away_team = parse_team(home.get("team")), parse_team(away.get("team"))
    home_score, away_score = integer(home.get("score")), integer(away.get("score"))
    tie = game.get("isTie") is True or (final and home_score is not None and home_score == away_score)
    winner_id = None
    if final and not tie and home_score is not None and away_score is not None and home_team and away_team:
        if home_score > away_score and home.get("isWinner") is not False and away.get("isWinner") is not True:
            winner_id = home_team.id
        if away_score > home_score and away.get("isWinner") is not False and home.get("isWinner") is not True:
            winner_id = away_team.id
    date = text(game.get("officialDate"))
    return PostseasonGame(
        id=game_id, number=integer(game.get("seriesGameNumber")) or 0,
        date=date if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", date) else None,
        home=home_team, away=away_team, home_score=home_score, away_score=away_score,
        status="Final · Tie" if tie else detail, final=final, tie=tie, winner_id=winner_id,
        live=not excluded and status.get("abstractGameState") == "Live",
        if_necessary=game.get("ifNecessary") == "Y", has_game_feed=game.get("gamedayType") == "P",
    )


def game_quality(game: PostseasonGame) -> int:
    if game.final:
        return 4
    if game.live:
        return 3
    if re.search(r"postpon|suspend", game.status, re.I):
        return 1
    return 2
