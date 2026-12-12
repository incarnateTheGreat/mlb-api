"""Optional seeds from complete final rank sets, never projected matchups."""

import re
from typing import Any

from app.league_metadata import MLB_LEAGUES
from app.models.postseason import PostseasonBracket, PostseasonTeam

from .parsing import integer, record


def rank(value: Any) -> int | None:
    if isinstance(value, str):
        value = value.strip().strip("\ufeff").strip()
        # Python float accepts underscores/Unicode digits; JavaScript Number does not.
        decimal = re.fullmatch(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", value)
        prefixed = re.fullmatch(r"(?:0[xX][0-9a-fA-F]+|0[bB][01]+|0[oO][0-7]+)", value)
        if not decimal and not prefixed:
            return None
        try:
            # Number(string) also accepts base-prefixed numeric rank strings.
            if prefixed:
                value = int(value, 0)
            else:
                value = float(value)
        except ValueError:
            return None
    return integer(value, 1)


def _expected_seed_count(year: int) -> int:
    if year == 2020:
        return 8
    if year >= 2022:
        return 6
    if year >= 2012:
        return 5
    return 4


def add_postseason_seeds(bracket: PostseasonBracket, payload: Any) -> None:
    if bracket.year < 1998 or not any(game.final or game.live for series in bracket.series for game in series.games):
        return
    records = record(payload).get("records")
    if not isinstance(records, list):
        return
    seeds: dict[int, int] = {}
    expected = _expected_seed_count(bracket.year)
    for league in MLB_LEAGUES:
        participants = {team.id for series in bracket.series if series.league == league.abbreviation for team in series.teams}
        if len(participants) != expected:
            continue
        teams: list[dict[str, Any]] = []
        for value in records:
            standings_group = record(value)
            if record(standings_group.get("league")).get("id") != league.id or not isinstance(standings_group.get("teamRecords"), list):
                continue
            teams.extend(record(team) for team in standings_group["teamRecords"]
                         if integer(record(record(team).get("team")).get("id"), 1) in participants)
        if len(teams) != expected or any(rank(team.get("divisionRank")) is None for team in teams):
            continue
        champions = [team for team in teams if rank(team.get("divisionRank")) == 1]
        runners_up = []
        if bracket.year == 2020:
            runners_up = [team for team in teams if rank(team.get("divisionRank")) == 2]
        wild_cards = [team for team in teams if team not in champions and team not in runners_up]
        if len(champions) != 3 or (bracket.year == 2020 and len(runners_up) != 3):
            continue
        groups = [champions, runners_up, wild_cards]
        valid = True
        for group in groups:
            key = "wildCardRank" if group is wild_cards else "leagueRank"
            ranks = [rank(team.get(key)) for team in group]
            if any(value is None for value in ranks) or len(set(ranks)) != len(ranks):
                valid = False
                break
            group.sort(key=lambda team: rank(team[key]) or 0)
        if not valid:
            continue
        for index, entry in enumerate(team for group in groups for team in group):
            seeds[record(entry.get("team"))["id"]] = index + 1

    def apply(team: PostseasonTeam | None) -> None:
        if team and team.id in seeds:
            team.seed = seeds[team.id]

    for series in bracket.series:
        for team in series.teams:
            apply(team)
        for game in series.games:
            apply(game.home)
            apply(game.away)
    apply(bracket.champion)
