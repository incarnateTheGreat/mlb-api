from copy import deepcopy

import pytest

from app.models.postseason import PostseasonTeam
from app.services.postseason.normalize import empty_bracket
from app.services.postseason.parsing import parse_game
from app.services.postseason.seeds import add_postseason_seeds, rank
from tests.postseason_helpers import NOW, raw_game


def seed_fixture(year=2024, league="AL", rows=None):
    count = 4
    if year == 2020:
        count = 8
    elif year >= 2022:
        count = 6
    elif year >= 2012:
        count = 5
    if rows is None:
        rows = []
        for index in range(count):
            division_rank = 3
            if index < 3:
                division_rank = 1
            elif year == 2020 and index < 6:
                division_rank = 2
            league_rank = index + 1
            if index == 2:
                league_rank = 4
            elif index == 3:
                league_rank = 3
            rows.append((index + 1, division_rank, league_rank, index - (5 if year == 2020 else 2), index < 3))
    bracket = empty_bracket(year, NOW)
    teams = [PostseasonTeam(id=row[0], name=f"Team {row[0]}") for row in rows]
    for index, series in enumerate(series for series in bracket.series if series.league == league):
        series.teams = [teams[(index * 2) % len(teams)].model_copy(), teams[(index * 2 + 1) % len(teams)].model_copy()]
    final = bracket.series[-1]
    final.teams = [teams[0].model_copy(), teams[1].model_copy()]
    final.games = [parse_game(raw_game(home=teams[0].id, away=teams[1].id))]
    bracket.champion = teams[0].model_copy()
    records = [{
        "team": {"id": id}, "divisionRank": str(division), "leagueRank": str(overall),
        "wildCardRank": str(wild) if wild is not None else None, "divisionChamp": flag,
    } for id, division, overall, wild, flag in rows]
    return bracket, {"records": [{"league": {"id": 103 if league == "AL" else 104}, "teamRecords": records}]}


def all_teams(bracket):
    teams = [team for series in bracket.series for team in series.teams]
    teams += [team for series in bracket.series for game in series.games for team in (game.home, game.away) if team]
    if bracket.champion:
        teams.append(bracket.champion)
    return teams


@pytest.mark.parametrize("year", [1998, 2012, 2020, 2024])
def test_seeding_formats_and_propagation(year):
    bracket, payload = seed_fixture(year)
    original = deepcopy(payload)
    add_postseason_seeds(bracket, payload)
    assert all(team.seed == team.id for team in all_teams(bracket))
    assert payload == original


@pytest.mark.parametrize(("year", "league", "rows"), [
    (2008, "AL", [(108, 1, 1, None, True), (139, 1, 2, None, True), (145, 1, 5, None, True), (111, 2, 3, 1, True)]),
    (2008, "NL", [(112, 1, 1, None, True), (143, 1, 2, None, True), (119, 1, 8, None, True), (158, 2, 3, 1, True)]),
    (2009, "NL", [(119, 1, 1, None, True), (143, 1, 2, None, True), (138, 1, 4, None, True), (115, 2, 3, 1, True)]),
    (2012, "NL", [(120, 1, 1, None, True), (113, 1, 2, None, True), (137, 1, 3, None, False), (144, 2, 4, 1, False), (138, 2, 5, 2, False)]),
    (2026, "NL", [(158, 1, 1, None, True), (119, 1, 2, None, True), (144, 1, 3, None, True), (135, 2, 4, 1, False), (112, 2, 5, 2, False), (143, 2, 6, 3, True)]),
])
def test_five_observed_division_champ_flag_mismatches(year, league, rows):
    # Reduced frontend regression records; final division ranks outrank flags.
    bracket, payload = seed_fixture(year, league, rows)
    payload["records"][0]["teamRecords"].reverse()
    add_postseason_seeds(bracket, payload)
    expected = {row[0]: index + 1 for index, row in enumerate(rows)}
    assert all(team.seed == expected[team.id] for team in all_teams(bracket))


def test_wild_card_tiebreak_rank_not_input_order():
    bracket, payload = seed_fixture()
    records = payload["records"][0]["teamRecords"]
    records[3]["wildCardRank"], records[4]["wildCardRank"] = "2", "1"
    records.reverse()
    add_postseason_seeds(bracket, payload)
    assert {team.seed for team in all_teams(bracket) if team.id == 4} == {5}
    assert {team.seed for team in all_teams(bracket) if team.id == 5} == {4}


@pytest.mark.parametrize("scenario", [
    "missing", "duplicate-rank", "incomplete", "missing-division", "ambiguous-division",
    "not-started", "historical", "unknown-league", "malformed", "incomplete-participants",
    "missing-wild-rank", "bad-runners-up",
])
def test_unknown_or_ambiguous_seed_sets_are_not_invented(scenario):
    bracket, payload = seed_fixture(2020 if scenario == "bad-runners-up" else 2024)
    records = payload["records"][0]["teamRecords"]
    if scenario == "missing":
        payload["records"] = []
    elif scenario == "duplicate-rank":
        records[0]["leagueRank"] = "2"
    elif scenario == "incomplete":
        records.pop()
    elif scenario == "missing-division":
        records[0]["divisionRank"] = ""
    elif scenario == "ambiguous-division":
        records[3]["divisionRank"] = "1"
    elif scenario == "not-started":
        bracket.series[-1].games[0].final = False
    elif scenario == "historical":
        bracket.year = 1997
    elif scenario == "unknown-league":
        payload["records"][0]["league"]["id"] = 160
    elif scenario == "malformed":
        payload = {"records": {}}
    elif scenario == "incomplete-participants":
        for series in bracket.series:
            series.teams = [team for team in series.teams if team.id != 6]
    elif scenario == "missing-wild-rank":
        records[-1]["wildCardRank"] = None
    elif scenario == "bad-runners-up":
        records[5]["divisionRank"] = "3"
    add_postseason_seeds(bracket, payload)
    assert all(team.seed is None for team in all_teams(bracket))


@pytest.mark.parametrize(("value", "expected"), [
    ("1", 1), (" 2 ", 2), ("1e1", 10), ("0x3", 3), (1.0, 1), (True, None),
    ("", None), (" ", None), ("1_0", None), ("1.5", None), (-1, None), (None, None),
    (float("nan"), None), (float("inf"), None), ({}, None), ([], None),
])
def test_rank_numeric_semantics(value, expected):
    assert rank(value) == expected
