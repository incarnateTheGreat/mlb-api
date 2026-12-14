from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from app.models.postseason import PostseasonBracket, PostseasonGame
from app.services.postseason.formats import get_postseason_format
from app.services.postseason.normalize import add_qualifiers, empty_bracket, normalize_postseason
from app.services.postseason.parsing import InvalidPostseasonPayload, parse_game, parse_team
from tests.postseason_helpers import NOW, raw_game, raw_series, world_payload


@pytest.mark.parametrize(("year", "count", "lengths"), [
    (1903, 1, [9]), (1904, 0, []), (1905, 1, [7]),
    (1918, 1, [7]), (1919, 1, [9]), (1920, 1, [9]), (1921, 1, [9]), (1922, 1, [7]),
    (1968, 1, [7]), (1969, 3, [5, 7]), (1980, 3, [5, 7]),
    (1981, 7, [5, 5, 7]), (1982, 3, [5, 7]), (1984, 3, [5, 7]),
    (1985, 3, [7, 7]), (1993, 3, [7, 7]), (1994, 0, []),
    (1995, 7, [5, 7, 7]), (2011, 7, [5, 7, 7]), (2012, 9, [1, 5, 7, 7]),
    (2019, 9, [1, 5, 7, 7]), (2020, 15, [3, 5, 7, 7]),
    (2021, 9, [1, 5, 7, 7]), (2022, 11, [3, 5, 7, 7]), (2026, 11, [3, 5, 7, 7]),
])
def test_format_boundaries(year, count, lengths):
    bracket = empty_bracket(year, NOW)
    assert len(bracket.series) == count
    assert [round.best_of for round in bracket.format.rounds] == lengths
    assert len({series.id for series in bracket.series}) == count
    assert bracket.fetched_at == "2026-12-12T12:00:00.000Z"
    assert (bracket.state == "none") == (year in (1904, 1994))


@pytest.mark.parametrize("year", [1902, True, 2020.5, "2020"])
def test_invalid_format_year(year):
    with pytest.raises(ValueError):
        get_postseason_format(year)


def test_contract_aliases_explicit_nulls_and_positive_ids():
    bracket = normalize_postseason(1968, world_payload(), NOW)
    wire = bracket.model_dump(by_alias=True)
    assert wire["schemaVersion"] == 1
    assert wire["leagues"] == [
        {"id": 103, "abbreviation": "AL", "name": "American League"},
        {"id": 104, "abbreviation": "NL", "name": "National League"},
    ]
    assert wire["champion"] == {"id": 111, "name": "Team 111", "seed": None}
    assert wire["series"][0]["wins"] == {"111": 4, "134": 0}
    assert wire["series"][0]["league"] is None
    assert wire["series"][0]["nextSeriesId"] is None
    assert PostseasonBracket.model_validate(wire) == bracket
    wire["champion"]["id"] = 0
    with pytest.raises(ValidationError):
        PostseasonBracket.model_validate(wire)


def test_best_of_nine_preserves_names_and_does_not_mutate_input():
    source = world_payload(5)
    for game in source["series"][0]["games"]:
        game["teams"]["home"]["team"]["name"] = "Boston Americans"
    original = deepcopy(source)
    bracket = normalize_postseason(1903, source, NOW)
    assert bracket.state == "ready"
    assert bracket.champion.name == "Boston Americans"
    assert bracket.series[0].wins == {"111": 5, "134": 0}
    assert source == original
    assert normalize_postseason(1903, world_payload(4), NOW).champion is None


def test_ties_and_more_games_than_nominal_series_length():
    games = [raw_game(i + 1, number=i + 1) for i in range(4)]
    games += [raw_game(i + 5, number=i + 5, home_score=0, away_score=3) for i in range(3)]
    games.append(raw_game(8, number=8, home_score=0, away_score=0))
    bracket = normalize_postseason(1912, {"series": [raw_series(games)]}, NOW)
    assert bracket.state == "ready"
    assert bracket.series[0].wins == {"111": 4, "134": 3}
    assert bracket.series[0].games[-1].status == "Final · Tie"
    assert bracket.series[0].games[-1].winner_id is None
    assert len(bracket.series[0].games) == 8


@pytest.mark.parametrize("detail", ["Postponed", "Suspended", "Canceled", "Not Necessary", "Forfeit"])
def test_excluded_final_statuses_do_not_count(detail):
    game = parse_game(raw_game(detail=detail))
    assert not game.final and not game.live
    assert game.winner_id is None


def test_duplicate_quality_tiebreakers_and_sorting():
    source = world_payload()
    games = source["series"][0]["games"]
    games.extend([raw_game(1, detail="Postponed"), raw_game(1), raw_game(2, status="Live")])
    games.reverse()
    source["series"].append({"series": {"gameType": "R"}})
    bracket = normalize_postseason(1968, source, NOW)
    assert bracket.state == "ready"
    assert bracket.series[0].wins["111"] == 4
    assert [game.id for game in bracket.series[0].games] == [1, 2, 3, 4]
    assert not bracket.has_live_games


@pytest.mark.parametrize("scores", [(None, 0), (0, None), (True, 0), (-1, 0), (1.5, 0)])
def test_missing_and_noninteger_scores_remain_unknown(scores):
    bracket = normalize_postseason(2026, {"series": [raw_series([
        raw_game(home_score=scores[0], away_score=scores[1]),
    ])]}, NOW)
    assert bracket.state == "partial"
    assert bracket.series[-1].games[0].winner_id is None
    assert "Some final games have missing or conflicting results." in bracket.notices


@pytest.mark.parametrize(("side", "flag"), [("home", False), ("away", True)])
def test_contradictory_winner_flags(side, flag):
    game = raw_game()
    game["teams"][side]["isWinner"] = flag
    parsed = parse_game(game)
    assert parsed.winner_id is None
    assert parsed.home_score == 3 and parsed.away_score == 0


@pytest.mark.parametrize("id", [None, True, 0, -1, "111", 1.5, [], {}])
def test_malformed_team_and_game_ids(id):
    assert parse_team({"id": id, "name": "Invalid"}) is None
    assert parse_game({"gamePk": id}) is None


def test_game_flags_date_and_float_json_numbers():
    game = raw_game(1.0, number=0, status="Live")
    game.update(ifNecessary="Y", gamedayType="P", officialDate="nonsense")
    parsed = parse_game(game)
    assert parsed.live and parsed.if_necessary and parsed.has_game_feed
    assert parsed.date is None and parsed.number == 0 and parsed.id == 1
    assert parsed.winner_id is None


@pytest.mark.parametrize("status", ["Preview", "Live", "Final"])
@pytest.mark.parametrize(("timestamp", "expected"), [
    ("2026-10-02T00:08:00Z", "2026-10-02T00:08:00Z"),
    ("2026-10-02T00:08:00+00:00", "2026-10-02T00:08:00Z"),
    ("2026-10-01T20:08:00-04:00", "2026-10-02T00:08:00Z"),
    ("2026-10-02T00:08:00+05:30", "2026-10-01T18:38:00Z"),
    ("2026-10-01T20:08:00.123456-04:00", "2026-10-02T00:08:00.123456Z"),
    ("2026-10-02T00:08:00.123Z", "2026-10-02T00:08:00.123000Z"),
])
def test_game_start_time_normalized_to_utc_without_changing_official_date(status, timestamp, expected):
    source = raw_game(status=status)
    source["gameDate"] = timestamp
    original = deepcopy(source)

    parsed = parse_game(source)

    assert parsed.start_time == expected
    assert parsed.date == "2026-10-01"
    assert parsed.model_dump(by_alias=True)["startTime"] == expected
    assert source == original


@pytest.mark.parametrize("timestamp", [
    None, "", "invalid", 1790899200, True, [], {},
    "2026-10-01", "2026-10-01T20:08:00", "2026-10-01T20:08:00.123",
    "2026-02-30T20:08:00Z", "2026-13-01T20:08:00Z", "2026-10-01T24:08:00Z",
    "2026-10-01T20:60:00Z", "2026-10-01T20:08:60Z",
    "2026-10-01T20:08:00+24:00", "2026-10-01T20:08:00+04:60",
    "2026-10-01T20:08:00-00:00", "2026-10-01T20:08:00 EST",
    "2026-10-01X20:08:00Z", "2026-10-01Z", "2026-10-01T20:08Z",
    "2026-10-01T20:08:00.1234567Z", "2026-10-01T20:08:00Zjunk",
    "0001-01-01T00:00:00+01:00", "9999-12-31T23:59:59-01:00",
])
def test_invalid_or_ambiguous_game_start_time_is_unknown(timestamp):
    source = raw_game(status="Preview")
    source["gameDate"] = timestamp

    parsed = parse_game(source)

    assert parsed.start_time is None
    assert parsed.date == "2026-10-01"


@pytest.mark.parametrize(("game_tbd", "status_tbd", "expected"), [
    (True, None, None), (None, True, None), (True, True, None),
    (True, False, None), (False, True, None),
    (False, False, "2026-10-02T00:08:00Z"),
])
def test_game_start_time_tbd_at_either_level_overrides_placeholder(game_tbd, status_tbd, expected):
    source = raw_game(status="Preview")
    source.update(gameDate="2026-10-02T00:08:00Z", startTimeTBD=game_tbd)
    source["status"]["startTimeTBD"] = status_tbd

    parsed = parse_game(source)

    assert parsed.start_time == expected
    assert parsed.date == "2026-10-01"


@pytest.mark.parametrize("status", [None, [], "Preview"])
def test_game_start_time_tolerates_malformed_status(status):
    source = raw_game()
    source.update(gameDate="2026-10-02T00:08:00Z", status=status)

    assert parse_game(source).start_time == "2026-10-02T00:08:00Z"


@pytest.mark.parametrize("official_date", [None, "invalid"])
def test_game_start_time_does_not_require_official_date(official_date):
    source = raw_game()
    source.update(gameDate="2026-10-02T00:08:00Z", officialDate=official_date)

    parsed = parse_game(source)

    assert parsed.start_time == "2026-10-02T00:08:00Z"
    assert parsed.date is None


def test_missing_game_start_time_is_optional_and_has_camel_case_alias():
    parsed = parse_game(raw_game(status="Preview"))
    wire = parsed.model_dump(by_alias=True)

    assert parsed.start_time is None
    assert wire["startTime"] is None
    assert "start_time" not in wire
    assert PostseasonGame.model_validate(wire).start_time is None

    del wire["startTime"]

    assert PostseasonGame.model_validate(wire).start_time is None

    wire["startTime"] = "2026-10-02T00:08:00Z"

    assert PostseasonGame.model_validate(wire).start_time == wire["startTime"]


@pytest.mark.parametrize("state", ["Top", "Bottom", "Middle", "End"])
@pytest.mark.parametrize(("inning", "ordinal"), [
    (1, "1st"), (2, "2nd"), (3, "3rd"), (5, "5th"), (9, "9th"),
    (10, "10th"), (11, "11th"), (12, "12th"), (13, "13th"),
    (21, "21st"), (22, "22nd"), (23, "23rd"), (5.0, "5th"),
])
def test_live_inning_labels_use_explicit_phase_and_numeric_ordinal(state, inning, ordinal):
    source = raw_game(status="Live", detail="In Progress")
    source["linescore"] = {"currentInning": inning, "inningState": state}
    original = deepcopy(source)

    parsed = parse_game(source)

    assert parsed.inning_label == f"{state} {ordinal}"
    assert parsed.status == "In Progress" and parsed.live and not parsed.final
    assert parsed.model_dump(by_alias=True)["inningLabel"] == f"{state} {ordinal}"
    assert source == original


@pytest.mark.parametrize("linescore", [
    None, [], "Top 5th", 5, True, {},
    {"inningState": "Top"},
    {"currentInning": 5},
    {"currentInningOrdinal": "5th", "inningState": "Top"},
    {"currentInning": 5, "inningHalf": "Top", "isTopInning": True},
    *[{"currentInning": value, "inningState": "Top"} for value in (
        None, True, False, 0, -1, 1.5, "5", [], {}, float("nan"), float("inf"),
    )],
    *[{"currentInning": 5, "inningState": value} for value in (
        None, True, 5, [], {}, "", "Unknown", "top", "Top ",
    )],
])
def test_missing_or_malformed_live_linescore_is_unknown(linescore):
    source = raw_game(status="Live", detail="In Progress")
    source["linescore"] = linescore

    parsed = parse_game(source)

    assert parsed.inning_label is None
    assert parsed.status == "In Progress" and parsed.live


@pytest.mark.parametrize("ordinal", [None, "", "invalid", "9th", 5, [], {}])
def test_inning_label_does_not_trust_upstream_ordinal(ordinal):
    source = raw_game(status="Live")
    source["linescore"] = {"currentInning": 5, "inningState": "Middle", "currentInningOrdinal": ordinal}

    assert parse_game(source).inning_label == "Middle 5th"


@pytest.mark.parametrize(("status", "detail"), [
    ("Preview", "Scheduled"), ("Final", "Final"), ("Final", "Game Over"),
    ("Live", "Suspended"), ("Live", "Postponed"), ("Live", "Canceled"),
    ("Live", "Not Necessary"), ("Live", "Forfeit"),
])
def test_non_live_games_ignore_leftover_linescore(status, detail):
    source = raw_game(status=status, detail=detail)
    source["linescore"] = {"currentInning": 5, "inningState": "Bottom"}

    parsed = parse_game(source)

    assert parsed.inning_label is None
    assert parsed.status == detail and not parsed.live


@pytest.mark.parametrize("status", [None, [], "Live", {}, {"detailedState": "In Progress"}])
def test_inning_label_requires_explicit_live_status(status):
    source = raw_game()
    source.update(status=status, linescore={"currentInning": 5, "inningState": "Top"})

    assert parse_game(source).inning_label is None


def test_missing_inning_label_is_optional_nullable_and_camel_case():
    parsed = parse_game(raw_game(status="Live"))
    wire = parsed.model_dump(by_alias=True)

    assert parsed.inning_label is None
    assert wire["inningLabel"] is None
    assert "inning_label" not in wire
    assert PostseasonGame.model_validate(wire).inning_label is None

    del wire["inningLabel"]

    assert PostseasonGame.model_validate(wire).inning_label is None

    wire["inningLabel"] = "Top 5th"

    assert PostseasonGame.model_validate(wire).inning_label == "Top 5th"


def test_incomplete_historical_pending_and_no_postseason():
    assert normalize_postseason(1903, {"series": []}, NOW).state == "unavailable"
    assert normalize_postseason(2026, {"series": []}, NOW).state == "pending"
    assert normalize_postseason(1904, None, NOW).state == "none"
    assert "strike" in normalize_postseason(1994, None, NOW).format.no_postseason
    with pytest.raises(InvalidPostseasonPayload):
        normalize_postseason(2026, {}, NOW)


def test_utc_year_and_timestamp():
    now = datetime(2027, 1, 1, 1, tzinfo=timezone(timedelta(hours=2)))
    bracket = normalize_postseason(2026, {"series": []}, now)
    assert bracket.state == "pending"
    assert bracket.fetched_at == "2026-12-31T23:00:00.000Z"


@pytest.mark.parametrize("year", [2003, 2004])
def test_mixed_league_groups_and_tbd_participants(year):
    games = [raw_game(i + 1, round="D", league="AL") for i in range(3)]
    games += [raw_game(i + 4, home=119, away=143, round="D", league="NL") for i in range(3)]
    tbd = raw_game(7, number=4, round="D", league="AL", status="Preview")
    tbd["teams"] = {"home": {}, "away": {}}
    games.append(tbd)
    bracket = normalize_postseason(year, {"series": [raw_series(games, "D")]}, NOW)
    actual = [series for series in bracket.series if series.games]
    assert [series.league for series in actual] == ["AL", "NL"]
    assert [series.winner_id for series in actual] == [111, 119]
    assert len(actual[0].games) == 4
    assert actual[0].games[-1].home is None


def test_participant_advancement_independent_of_source_order():
    source = {"series": [
        raw_series([raw_game(1, round="F", league="AL")], "F", "F-99"),
        raw_series([raw_game(2, home=147, away=111, round="D", league="AL")], "D", "D-7"),
        raw_series([raw_game(3, home=100, away=101, round="D", league="AL")], "D", "D-1"),
    ]}
    bracket = normalize_postseason(2012, source, NOW)
    wildcard = next(series for series in bracket.series if series.id == "AL-F-1")
    assert wildcard.winner_id == 111
    assert wildcard.next_series_id == "AL-D-2"
    source["series"].reverse()
    assert normalize_postseason(2012, source, NOW) == bracket


def test_unknown_advancement_withheld_and_single_destination_propagated():
    bracket = normalize_postseason(2026, {"series": [raw_series([
        raw_game(1, round="F", league="AL", status="Live"),
    ], "F")]}, NOW)
    assert bracket.series[0].next_series_id is None
    assert bracket.has_live_games
    bracket = normalize_postseason(2026, {"series": [raw_series([
        raw_game(i + 1, round="L", league="AL") for i in range(4)
    ], "L")]}, NOW)
    assert bracket.series[-3].winner_id == 111
    assert bracket.series[-3].next_series_id == "MLB-W-1"
    assert bracket.series[-1].teams[0].id == 111
    assert bracket.series[-1].wins == {"111": 0}


def test_overfull_series_and_cross_series_duplicates_flagged():
    bracket = normalize_postseason(2026, world_payload(5), NOW)
    assert bracket.series[-1].winner_id is None
    assert "Some series results are inconsistent; their winner is not confirmed." in bracket.notices
    games = [raw_game(1, round="D", league="AL"), raw_game(1, round="D", league="NL")]
    bracket = normalize_postseason(2026, {"series": [raw_series(games, "D")]}, NOW)
    assert "A game was listed in more than one series." in bracket.notices


def test_malformed_nested_records_and_unknown_leagues_are_safe():
    bracket = normalize_postseason(2026, {"series": [None, [], {},
        raw_series([raw_game(round="L", league="WBC")], "L"),
        raw_series([raw_game(round="D", league="AL")], "L"),
        raw_series([{**raw_game(), "gamePk": False}]),
    ]}, NOW)
    assert bracket.state == "unavailable"
    assert bracket.notices == [
        "Some series records could not be read.",
        "Some series are missing league information.",
        "Some game records have conflicting round information.",
        "Some game records could not be read.",
    ]


def test_qualifiers_only_clinched_unplaced_unique_mlb_teams():
    bracket = normalize_postseason(2026, world_payload(1), NOW)

    def team(id):
        return {"team": {"id": id, "name": f"Team {id}"}, "clinched": True}

    payload = {"records": [
        {"league": {"id": 103}, "teamRecords": [team(111), team(7), team(7), {**team(8), "clinched": "true"}]},
        {"league": {"id": 104}, "teamRecords": [team(9), team(7)]},
        {"league": {"id": 160}, "teamRecords": [team(10)]},
        {"league": {"id": 999}, "teamRecords": [team(11)]}, None,
    ]}
    add_qualifiers(bracket, payload)
    assert [(item.league, item.team.id, item.team.seed) for item in bracket.qualifiers] == [("AL", 7, None), ("NL", 9, None)]
    assert not any(team.id == 7 for series in bracket.series for team in series.teams)
    with pytest.raises(InvalidPostseasonPayload):
        add_qualifiers(bracket, [])
