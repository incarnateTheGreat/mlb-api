"""
Season-long division race: each club's running record, day by day.

Built from one standings request (who is in the division, in rank order)
and one schedule request (every decided game for those clubs). Points are
end-of-day records, so a doubleheader moves a line once, not twice.
"""

from typing import Any, Optional

from app.services.memory_cache import cached_division_race


def _find_division(standings: dict[str, Any], division_id: int) -> Optional[dict]:
    for record in standings.get("records", []):
        if (record.get("division") or {}).get("id") == division_id:
            return record

    return None


def _decided_games(schedule: dict[str, Any]) -> list[tuple[str, int, int]]:
    """
    (date, winner_id, loser_id) for each decided game, oldest first.

    A postponed or suspended game keeps its gamePk and is listed again on the
    date it is finished. The latest listing is the one that was decided, so
    it replaces any earlier one.
    """
    latest: dict[int, tuple[str, dict]] = {}

    for day in schedule.get("dates", []):
        for game in day.get("games", []):
            game_pk = game.get("gamePk")
            official_date = game.get("officialDate")
            is_final = (game.get("status") or {}).get("abstractGameState") == "Final"

            if game_pk is None or not official_date or not is_final:
                continue

            previous = latest.get(game_pk)

            if previous is None or official_date >= previous[0]:
                latest[game_pk] = (official_date, game)

    results = []

    for official_date, game in latest.values():
        teams = game.get("teams") or {}
        away = teams.get("away") or {}
        home = teams.get("home") or {}

        if away.get("isWinner") is True:
            winner, loser = away, home
        elif home.get("isWinner") is True:
            winner, loser = home, away
        else:
            continue

        results.append((
            official_date,
            (winner.get("team") or {}).get("id"),
            (loser.get("team") or {}).get("id"),
        ))

    return sorted(results, key=lambda result: result[0])


def build_division_race(
    record: dict[str, Any], schedule: dict[str, Any], season: int
) -> dict[str, Any]:
    """Shape one standings division record plus its schedule into race lines."""
    division = record.get("division") or {}
    teams = [entry.get("team") or {} for entry in record.get("teamRecords", [])]

    wins = {team.get("id"): 0 for team in teams}
    losses = {team.get("id"): 0 for team in teams}
    by_day: dict[int, dict[str, tuple[int, int]]] = {team_id: {} for team_id in wins}
    through = None

    for official_date, winner_id, loser_id in _decided_games(schedule):
        if winner_id in wins:
            wins[winner_id] += 1
            by_day[winner_id][official_date] = (wins[winner_id], losses[winner_id])
            through = official_date

        if loser_id in losses:
            losses[loser_id] += 1
            by_day[loser_id][official_date] = (wins[loser_id], losses[loser_id])
            through = official_date

    return {
        "season": season,
        "division": {
            "id": division.get("id"),
            "name": division.get("name", ""),
            "short_name": division.get("nameShort") or division.get("name", ""),
        },
        "through": through,
        "teams": [
            {
                "team_id": team.get("id"),
                "name": team.get("name", ""),
                "team_name": team.get("teamName") or team.get("name", ""),
                "abbreviation": team.get("abbreviation", ""),
                "wins": wins[team.get("id")],
                "losses": losses[team.get("id")],
                "points": [
                    {"date": day, "wins": day_wins, "losses": day_losses}
                    for day, (day_wins, day_losses) in by_day[team.get("id")].items()
                ],
            }
            for team in teams
        ],
    }


@cached_division_race
async def fetch_division_race(
    client: Any, year: int, division_id: int
) -> Optional[dict[str, Any]]:
    """The race for one division and season, or None if it did not exist."""
    standings = await client.get_division_records(year)
    record = _find_division(standings, division_id)

    if record is None:
        return None

    team_ids = [
        (entry.get("team") or {}).get("id")
        for entry in record.get("teamRecords", [])
    ]
    schedule = await client.get_season_results(year, team_ids)

    return build_division_race(record, schedule, year)
