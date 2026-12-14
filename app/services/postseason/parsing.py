"""Narrow, tolerant upstream readers; never use Python truthiness for JS numbers."""

import math
import re
from datetime import datetime, timezone
from typing import Any

from app.models.postseason import PostseasonBases, PostseasonGame, PostseasonTeam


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


def parse_start_time(game: dict[str, Any]) -> str | None:
    """Read an explicit, timezone-aware gameDate; never infer time from officialDate."""
    status = record(game.get("status"))
    if game.get("startTimeTBD") is True or status.get("startTimeTBD") is True:
        return None

    value = text(game.get("gameDate"))
    # Limit fromisoformat's permissive grammar to complete timestamps with a
    # real UTC offset. In RFC 3339, -00:00 denotes an unknown local offset.
    pattern = (
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
        r"(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
    )
    if not re.fullmatch(pattern, value) or value.endswith("-00:00"):
        return None

    try:
        timestamp = datetime.fromisoformat(value)
        return timestamp.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    except (ValueError, OverflowError):
        # Invalid calendar/clock values or UTC conversion outside datetime's range.
        return None


def parse_inning_label(value: Any) -> str | None:
    """Read a hydrated live linescore; never guess the phase from inningHalf."""
    linescore = record(value)
    inning = integer(linescore.get("currentInning"), 1)
    state = text(linescore.get("inningState"))

    if inning is None or state not in ("Top", "Bottom", "Middle", "End"):
        return None

    # Derive the ordinal from the validated number rather than trusting a
    # missing/malformed currentInningOrdinal. 11th–13th are special cases.
    suffix = "th"
    if inning % 100 not in (11, 12, 13):
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(inning % 10, "th")

    return f"{state} {inning}{suffix}"


def is_active_half_inning(linescore: dict[str, Any]) -> bool:
    return (
        integer(linescore.get("currentInning"), 1) is not None
        and text(linescore.get("inningState")) in ("Top", "Bottom")
    )


def parse_pitch_count(value: Any, maximum: int) -> int | None:
    """Keep terminal pitch counts, but never coerce booleans, floats or strings."""
    if type(value) is not int or not 0 <= value <= maximum:
        return None

    return value


def parse_bases(value: Any) -> PostseasonBases | None:
    """Read runner objects only during an active half-inning (caller gates status)."""
    linescore = record(value)
    if not is_active_half_inning(linescore):
        return None

    offense = record(linescore.get("offense"))
    bases: dict[str, bool] = {}

    for base in ("first", "second", "third"):
        if base not in offense:
            bases[base] = False
            continue

        # MLB supplies runner objects with positive person IDs, not booleans.
        # An explicit malformed runner makes the entire snapshot unknown.
        if integer(record(offense[base]).get("id"), 1) is None:
            return None

        bases[base] = True

    # Known empty MLB offense has batting metadata but no runner keys. A bare
    # {} (or unrelated/malformed metadata) is not evidence of three empty bases.
    known_offense = any(
        integer(record(offense.get(key)).get("id"), 1) is not None
        for key in ("batter", "team")
    )
    if not any(bases.values()) and not known_offense:
        return None

    return PostseasonBases(**bases)


def parse_game(value: Any) -> PostseasonGame | None:
    game = record(value)
    game_id = integer(game.get("gamePk"), 1)
    if game_id is None:
        return None
    status = record(game.get("status"))
    detail = text(status.get("detailedState")) or text(status.get("abstractGameState")) or "Status unavailable"
    excluded = bool(re.search(r"postpon|suspend|cancel|not necessary|forfeit", detail, re.I))
    final = not excluded and status.get("abstractGameState") == "Final"
    live = not excluded and status.get("abstractGameState") == "Live"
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

    active_linescore = record(game.get("linescore"))
    if not live or detail != "In Progress" or not is_active_half_inning(active_linescore):
        active_linescore = {}

    return PostseasonGame(
        id=game_id, number=integer(game.get("seriesGameNumber")) or 0,
        date=date if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", date) else None,
        start_time=parse_start_time(game),
        home=home_team, away=away_team, home_score=home_score, away_score=away_score,
        status="Final · Tie" if tie else detail, final=final, tie=tie, winner_id=winner_id,
        inning_label=parse_inning_label(game.get("linescore")) if live else None,
        bases=parse_bases(active_linescore),
        balls=parse_pitch_count(active_linescore.get("balls"), 4),
        strikes=parse_pitch_count(active_linescore.get("strikes"), 3),
        outs=parse_pitch_count(active_linescore.get("outs"), 3),
        live=live,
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
