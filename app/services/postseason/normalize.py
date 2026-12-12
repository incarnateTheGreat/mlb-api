"""Pure postseason normalization and participant-based advancement.

The input is untrusted MLB JSON. Outputs are typed models; enrichers mutate those
models, never the source payload. The fixed clock makes parity tests repeatable.
"""

from datetime import datetime, timezone
from typing import Any, cast

from app.league_metadata import MLB_LEAGUES
from app.models.postseason import (
    PostseasonBracket,
    PostseasonGame,
    PostseasonLeague,
    PostseasonLeagueMetadata,
    PostseasonQualifier,
    PostseasonRound,
    PostseasonSeries,
)

from .formats import get_postseason_format
from .parsing import InvalidPostseasonPayload, game_quality, parse_game, parse_team, record, text


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def empty_bracket(year: int, now: datetime | None = None) -> PostseasonBracket:
    now = (now or utc_now()).astimezone(timezone.utc)
    format = get_postseason_format(year)
    series: list[PostseasonSeries] = []
    for round in format.rounds:
        leagues: list[PostseasonLeague | None] = [league.abbreviation for league in MLB_LEAGUES]
        if round.round == "W":
            leagues = [None]
        for league in leagues:
            for index in range(round.per_league or 1):
                prefix = f"{league} " if league else ""
                suffix = f" {index + 1}" if round.per_league > 1 else ""
                series.append(PostseasonSeries(
                    id=f"{league or 'MLB'}-{round.round}-{index + 1}", round=round.round,
                    league=league, title=f"{prefix}{round.title}{suffix}", best_of=round.best_of,
                ))
    return PostseasonBracket(
        year=year, leagues=[PostseasonLeagueMetadata(**league._asdict()) for league in MLB_LEAGUES],
        format=format, series=series, state="none" if format.no_postseason else "pending",
        fetched_at=now.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
    )


def connect_series(bracket: PostseasonBracket) -> None:
    """Source order and source ID suffixes do not encode historical advancement."""
    rounds = [round.round for round in bracket.format.rounds]
    for series in bracket.series:
        index = rounds.index(series.round) + 1
        if index >= len(rounds):
            continue
        candidates = [entry for entry in bracket.series if entry.round == rounds[index]
                      and (entry.league == series.league or entry.league is None)]
        participants = {team.id for team in series.teams}
        if series.winner_id is not None:
            participants = {series.winner_id}
        matches = [entry for entry in candidates if any(team.id in participants for team in entry.teams)]
        next_series = None
        if len(matches) == 1:
            next_series = matches[0]
        elif len(candidates) == 1:
            next_series = candidates[0]
        if next_series is None:
            continue
        series.next_series_id = next_series.id
        winner = next((team for team in series.teams if team.id == series.winner_id), None)
        if winner and len(next_series.teams) < 2 and all(team.id != winner.id for team in next_series.teams):
            next_series.teams.append(winner)
            next_series.wins[str(winner.id)] = 0


def _league(game: dict[str, Any]) -> PostseasonLeague | None:
    description = text(game.get("seriesDescription"))
    return next((league.abbreviation for league in MLB_LEAGUES
                 if description.startswith(f"{league.abbreviation} ")), None)


def _pair(game: dict[str, Any]) -> str | None:
    teams = record(game.get("teams"))
    home = parse_team(record(teams.get("home")).get("team"))
    away = parse_team(record(teams.get("away")).get("team"))
    if home and away:
        return "-".join(str(id) for id in sorted([home.id, away.id]))
    return None


def normalize_postseason(year: int, payload: Any, now: datetime | None = None) -> PostseasonBracket:
    now = (now or utc_now()).astimezone(timezone.utc)
    bracket = empty_bracket(year, now)
    if bracket.state == "none":
        return bracket
    data = record(payload)
    if not isinstance(data.get("series"), list):
        raise InvalidPostseasonPayload("Invalid postseason response: missing series")
    # Dict insertion order matches the frontend Set's notice ordering.
    issues: dict[str, None] = {}
    groups: dict[str, tuple[PostseasonRound, PostseasonLeague | None, list[Any]]] = {}
    for value in data["series"]:
        raw = record(value)
        metadata = record(raw.get("series"))
        round = text(metadata.get("gameType"))
        if round == "R":
            continue
        if round not in ("F", "D", "L", "W") or not isinstance(raw.get("games"), list) or not text(metadata.get("id")):
            issues["Some series records could not be read."] = None
            continue
        for value in raw["games"]:
            raw_game = record(value)
            league = _league(raw_game)
            if round != "W" and league is None:
                issues["Some series are missing league information."] = None
                continue
            known_pairs = {
                pair for entry in raw["games"]
                if (round == "W" or _league(record(entry)) == league)
                and (pair := _pair(record(entry))) is not None
            }
            pair = _pair(raw_game)
            if pair is None and len(known_pairs) == 1:
                pair = next(iter(known_pairs))
            if pair is None:
                pair = text(metadata.get("id"))
            key = f"{round}-{league or 'MLB'}-{pair}"
            if key not in groups:
                groups[key] = (cast(PostseasonRound, round), league, [])
            groups[key][2].append(value)
    occupied: set[str] = set()
    global_games: set[int] = set()
    for key in sorted(groups):
        round, league, values = groups[key]
        slot = next((entry for entry in bracket.series if entry.round == round
                     and entry.league == league and entry.id not in occupied), None)
        if slot is None:
            issues["The available series do not match this season’s expected format."] = None
            continue
        occupied.add(slot.id)
        slot.placeholder = False
        games: dict[int, PostseasonGame] = {}
        for value in values:
            raw = record(value)
            if "gameType" in raw and raw["gameType"] != round:
                issues["Some game records have conflicting round information."] = None
                continue
            game = parse_game(raw)
            if game is None:
                issues["Some game records could not be read."] = None
                continue
            previous = games.get(game.id)
            if previous is None or game_quality(game) > game_quality(previous):
                games[game.id] = game
        slot.games = sorted(games.values(), key=lambda game: (game.number, game.date or ""))
        for game in slot.games:
            if game.id in global_games:
                issues["A game was listed in more than one series."] = None
            global_games.add(game.id)
            for team in (game.home, game.away):
                if team and all(entry.id != team.id for entry in slot.teams):
                    slot.teams.append(team)
            if game.final and (game.home is None or game.away is None or game.home_score is None
                               or game.away_score is None or (not game.tie and game.winner_id is None)):
                issues["Some final games have missing or conflicting results."] = None
            if game.winner_id is not None:
                winner_key = str(game.winner_id)
                slot.wins[winner_key] = slot.wins.get(winner_key, 0) + 1
        for team in slot.teams:
            slot.wins.setdefault(str(team.id), 0)
        needed = slot.best_of // 2 + 1
        winners = [team for team in slot.teams if slot.wins[str(team.id)] >= needed]
        if len(slot.teams) > 2 or len(winners) > 1 or any(slot.wins[str(team.id)] > needed for team in winners):
            issues["Some series results are inconsistent; their winner is not confirmed."] = None
        elif len(winners) == 1:
            slot.winner_id = winners[0].id
    connect_series(bracket)
    world_series = next((series for series in bracket.series if series.round == "W"), None)
    if world_series:
        bracket.champion = next((team for team in world_series.teams if team.id == world_series.winner_id), None)
    bracket.has_live_games = any(game.live for series in bracket.series for game in series.games)
    has_games = any(series.games for series in bracket.series)
    if year < now.year and any(series.winner_id is None for series in bracket.series):
        issues["Historical results are incomplete. Only available records are shown."] = None
    bracket.notices = list(issues)
    if issues:
        bracket.state = "partial" if has_games else "unavailable"
    else:
        bracket.state = "ready" if has_games else "pending"
    return bracket


def add_qualifiers(bracket: PostseasonBracket, payload: Any) -> None:
    data = record(payload)
    if not isinstance(data.get("records"), list):
        raise InvalidPostseasonPayload("Invalid standings response")
    placed = {team.id for series in bracket.series for team in series.teams}
    for value in data["records"]:
        standings = record(value)
        league_id = record(standings.get("league")).get("id")
        league = next((entry.abbreviation for entry in MLB_LEAGUES if entry.id == league_id), None)
        if league is None or not isinstance(standings.get("teamRecords"), list):
            continue
        for value in standings["teamRecords"]:
            entry = record(value)
            team = parse_team(entry.get("team"))
            if entry.get("clinched") is True and team and team.id not in placed:
                bracket.qualifiers.append(PostseasonQualifier(league=league, team=team))
                placed.add(team.id)
