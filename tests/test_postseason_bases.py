"""Base occupancy contract and tolerant parsing of hydrated MLB runner objects."""

from copy import deepcopy
from itertools import product

import pytest
from pydantic import ValidationError

from app.models.postseason import PostseasonGame
from app.services.postseason.parsing import parse_game
from tests.postseason_helpers import raw_game

# Selected fields observed on 2026-12-13 from:
# https://statsapi.mlb.com/api/v1/schedule/postseason/series?sportId=1&season=2025&hydrate=linescore
# Game 813027 had first.id=660271; 813026 had batting metadata, no runner keys.
# Both were FINAL with stale Top/Bottom linescores. Live status below is synthetic
# to exercise the same offense shape; these are not claims of historical live state.
OBSERVED_OFFENSE = {
    "first": {
        "id": 660271, "fullName": "Shohei Ohtani",
        "link": "/api/v1/people/660271", "nameSlug": "shohei-ohtani-660271",
    },
    "batter": {"id": 605141, "fullName": "Mookie Betts"},
    "team": {"id": 119, "name": "Los Angeles Dodgers"},
    "battingOrder": 2,
}
OBSERVED_EMPTY_OFFENSE = {
    "batter": {"id": 662139, "fullName": "Daulton Varsho"},
    "team": {"id": 141, "name": "Toronto Blue Jays"},
    "battingOrder": 5,
}


def live_game(offense):
    source = raw_game(status="Live", detail="In Progress")
    source["linescore"] = {"currentInning": 5, "inningState": "Top", "offense": offense}
    return source


@pytest.mark.parametrize(("offense", "expected"), [
    (OBSERVED_OFFENSE, {"first": True, "second": False, "third": False}),
    (OBSERVED_EMPTY_OFFENSE, {"first": False, "second": False, "third": False}),
])
def test_observed_mlb_offense_shape(offense, expected):
    source = live_game(deepcopy(offense))
    original = deepcopy(source)

    parsed = parse_game(source)

    assert parsed.model_dump(by_alias=True)["bases"] == expected
    assert source == original

    source["status"] = {"abstractGameState": "Final", "detailedState": "Final"}

    assert parse_game(source).bases is None


@pytest.mark.parametrize("state", ["Top", "Bottom"])
@pytest.mark.parametrize("occupied", list(product((False, True), repeat=3)))
def test_all_base_combinations_use_runner_ids_not_truthiness(state, occupied):
    names = ("first", "second", "third")
    offense = deepcopy(OBSERVED_EMPTY_OFFENSE)
    offense.update({base: {"id": 660271 + index} for index, (base, present) in
                    enumerate(zip(names, occupied)) if present})
    source = live_game(offense)
    source["linescore"].update(inningState=state, currentInning=5.0)

    parsed = parse_game(source)

    assert parsed.bases.model_dump() == dict(zip(names, occupied))
    assert parsed.inning_label == f"{state} 5th"


@pytest.mark.parametrize("offense", [
    None, {}, [], True, False, 1, "empty",
    {"unknown": {"id": 123}}, {"battingOrder": 1}, {"pitcher": {"id": 123}},
    {"batter": {}}, {"team": {"id": True}}, {"batter": {"id": "123"}},
])
def test_unknown_offense_is_not_empty_bases(offense):
    assert parse_game(live_game(offense)).bases is None


@pytest.mark.parametrize("linescore", [
    None, {}, [], True, "Top 5th",
    {"currentInning": 5, "inningState": "Top"},
])
def test_missing_linescore_or_offense_is_unknown(linescore):
    source = live_game(OBSERVED_OFFENSE)
    source["linescore"] = linescore

    assert parse_game(source).bases is None


@pytest.mark.parametrize("base", ["first", "second", "third"])
@pytest.mark.parametrize("runner", [
    None, {}, [], True, False, 660271, "660271",
    {"id": None}, {"id": True}, {"id": 0}, {"id": -1}, {"id": 1.5},
    {"id": "660271"}, {"id": float("nan")}, {"id": float("inf")},
    {"fullName": "Unknown runner"},
])
def test_malformed_runner_makes_snapshot_unknown_even_with_batting_metadata(base, runner):
    offense = {**OBSERVED_OFFENSE, base: runner}

    assert parse_game(live_game(offense)).bases is None


@pytest.mark.parametrize("offense", [{"batter": {"id": 123}}, {"team": {"id": 119}}])
def test_known_offense_without_runners_is_empty(offense):
    assert parse_game(live_game(offense)).bases.model_dump() == {
        "first": False, "second": False, "third": False,
    }


def test_runner_id_alone_is_evidence_and_missing_bases_are_empty():
    parsed = parse_game(live_game({"second": {"id": 660271.0}}))

    assert parsed.bases.model_dump() == {"first": False, "second": True, "third": False}


@pytest.mark.parametrize("inning", [None, True, False, 0, -1, 1.5, "5", [], {}, float("nan"), float("inf")])
def test_bases_require_valid_positive_inning(inning):
    source = live_game(OBSERVED_OFFENSE)
    source["linescore"]["currentInning"] = inning

    assert parse_game(source).bases is None


@pytest.mark.parametrize("state", [None, "Middle", "End", "top", "Bottom ", "", [], {}, True])
def test_bases_require_explicit_active_half_inning(state):
    source = live_game(OBSERVED_OFFENSE)
    source["linescore"].update(inningState=state, inningHalf="Top", isTopInning=True)

    assert parse_game(source).bases is None


@pytest.mark.parametrize(("status", "detail"), [
    ("Final", "Final"), ("Final", "In Progress"), ("Preview", "Scheduled"),
    ("Preview", "In Progress"), ("Live", "Delayed: Rain"), ("Live", "Delayed"),
    ("Live", "Suspended"), ("Live", "Postponed"), ("Live", "Canceled"),
    ("Live", "Not Necessary"), ("Live", "Forfeit"), ("Live", "Warmup"),
    ("Live", "Manager Challenge"), ("Live", "Live"),
])
def test_bases_hidden_outside_live_in_progress_without_changing_status(status, detail):
    source = live_game(OBSERVED_OFFENSE)
    source["status"] = {"abstractGameState": status, "detailedState": detail}

    parsed = parse_game(source)

    assert parsed.bases is None
    assert parsed.status == detail


@pytest.mark.parametrize("status", [None, [], {}, {"detailedState": "In Progress"}, {"abstractGameState": "Live"}])
def test_bases_require_both_explicit_live_and_in_progress_status(status):
    source = live_game(OBSERVED_OFFENSE)
    source["status"] = status

    assert parse_game(source).bases is None


def test_bases_optional_nullable_and_boolean_wire_contract():
    wire = parse_game(live_game(OBSERVED_OFFENSE)).model_dump(by_alias=True)

    assert PostseasonGame.model_validate(wire).model_dump(by_alias=True) == wire

    wire["bases"] = None

    assert PostseasonGame.model_validate(wire).bases is None

    del wire["bases"]

    assert PostseasonGame.model_validate(wire).bases is None
    assert parse_game(raw_game()).model_dump(by_alias=True)["bases"] is None


@pytest.mark.parametrize("bases", [
    {}, True, [], {"first": True, "second": False},
    {"first": True, "second": False, "third": False, "home": True},
    *[{"first": value, "second": False, "third": False} for value in (None, 0, 1, "true", {}, [])],
])
def test_wire_bases_rejects_partial_objects_and_non_booleans(bases):
    wire = parse_game(raw_game()).model_dump(by_alias=True)
    wire["bases"] = bases

    with pytest.raises(ValidationError):
        PostseasonGame.model_validate(wire)
