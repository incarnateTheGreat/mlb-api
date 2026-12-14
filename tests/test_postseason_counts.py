"""Strict nullable counts from the existing hydrated postseason linescore."""

from copy import deepcopy

import pytest
from pydantic import ValidationError

from app.models.postseason import PostseasonGame
from app.services.postseason.parsing import parse_game
from tests.postseason_helpers import raw_game

COUNT_LIMITS = [("balls", 4), ("strikes", 3), ("outs", 3)]
INVALID_COUNTS = [
    True, False, -1, 5, 1.0, 1.5, "0", "2", "", [], {},
    float("nan"), float("inf"), float("-inf"),
]


def live_game():
    source = raw_game(status="Live", detail="In Progress")
    source["linescore"] = {
        "currentInning": 5,
        "inningState": "Top",
        "balls": 2,
        "strikes": 1,
        "outs": 0,
        "offense": {"first": {"id": 660271}},
    }

    return source


@pytest.mark.parametrize("state", ["Top", "Bottom"])
@pytest.mark.parametrize(("field", "maximum"), COUNT_LIMITS)
def test_each_legal_count_including_zero_and_terminal_states(state, field, maximum):
    for value in range(maximum + 1):
        source = live_game()
        source["linescore"].update(inningState=state, currentInning=5.0)
        source["linescore"][field] = value
        original = deepcopy(source)

        parsed = parse_game(source)
        wire = parsed.model_dump(by_alias=True)

        assert wire[field] == value
        assert type(wire[field]) is int
        assert PostseasonGame.model_validate(wire).model_dump(by_alias=True) == wire
        assert parsed.inning_label == f"{state} 5th"
        assert parsed.bases.first is True
        assert source == original


@pytest.mark.parametrize(("field", "maximum"), COUNT_LIMITS)
@pytest.mark.parametrize("value", [None, *INVALID_COUNTS])
def test_malformed_count_is_independently_unknown(field, maximum, value):
    source = live_game()
    source["linescore"][field] = value

    wire = parse_game(source).model_dump(by_alias=True)

    for name, _ in COUNT_LIMITS:
        expected = None if name == field else source["linescore"][name]
        assert wire[name] == expected

    assert wire["bases"] == {"first": True, "second": False, "third": False}


@pytest.mark.parametrize(("field", "maximum"), COUNT_LIMITS)
def test_count_above_its_own_limit_is_unknown(field, maximum):
    source = live_game()
    source["linescore"][field] = maximum + 1

    assert getattr(parse_game(source), field) is None


@pytest.mark.parametrize(("field", "maximum"), COUNT_LIMITS)
def test_missing_count_is_unknown_not_zero(field, maximum):
    source = live_game()
    del source["linescore"][field]

    assert getattr(parse_game(source), field) is None


@pytest.mark.parametrize("linescore", [None, {}, [], True, "Top 5th"])
def test_missing_or_malformed_linescore_has_unknown_counts(linescore):
    source = live_game()
    source["linescore"] = linescore

    parsed = parse_game(source)

    assert (parsed.balls, parsed.strikes, parsed.outs) == (None, None, None)


@pytest.mark.parametrize("inning", [None, True, False, 0, -1, 1.5, "5", [], {}, float("nan"), float("inf")])
def test_counts_require_valid_positive_inning(inning):
    source = live_game()
    source["linescore"]["currentInning"] = inning

    parsed = parse_game(source)

    assert (parsed.balls, parsed.strikes, parsed.outs) == (None, None, None)


@pytest.mark.parametrize("state", [None, "Middle", "End", "top", "Bottom ", "", [], {}, True])
def test_counts_require_explicit_active_half_inning(state):
    source = live_game()
    source["linescore"].update(inningState=state, inningHalf="Top", isTopInning=True)

    parsed = parse_game(source)

    assert (parsed.balls, parsed.strikes, parsed.outs) == (None, None, None)


@pytest.mark.parametrize(("status", "detail"), [
    ("Final", "Final"), ("Final", "In Progress"), ("Preview", "Scheduled"),
    ("Preview", "In Progress"), ("Live", "Delayed: Rain"), ("Live", "Delayed"),
    ("Live", "Suspended"), ("Live", "Postponed"), ("Live", "Canceled"),
    ("Live", "Not Necessary"), ("Live", "Forfeit"), ("Live", "Warmup"),
    ("Live", "Manager Challenge"), ("Live", "Live"),
])
def test_counts_hidden_outside_live_in_progress(status, detail):
    source = live_game()
    source["status"] = {"abstractGameState": status, "detailedState": detail}

    parsed = parse_game(source)

    assert (parsed.balls, parsed.strikes, parsed.outs) == (None, None, None)
    assert parsed.status == detail


@pytest.mark.parametrize("status", [None, [], {}, {"detailedState": "In Progress"}, {"abstractGameState": "Live"}])
def test_counts_require_both_explicit_live_and_in_progress_status(status):
    source = live_game()
    source["status"] = status

    parsed = parse_game(source)

    assert (parsed.balls, parsed.strikes, parsed.outs) == (None, None, None)


def test_counts_do_not_require_known_base_occupancy():
    source = live_game()
    del source["linescore"]["offense"]

    parsed = parse_game(source)

    assert (parsed.balls, parsed.strikes, parsed.outs) == (2, 1, 0)
    assert parsed.bases is None


def test_wire_counts_are_optional_nullable_and_default_to_null():
    wire = parse_game(raw_game()).model_dump(by_alias=True)

    for field, _ in COUNT_LIMITS:
        assert wire[field] is None
        del wire[field]

    restored = PostseasonGame.model_validate(wire).model_dump(by_alias=True)

    for field, _ in COUNT_LIMITS:
        assert restored[field] is None

    assert PostseasonGame.model_validate(restored).model_dump(by_alias=True) == restored


@pytest.mark.parametrize(("field", "maximum"), COUNT_LIMITS)
@pytest.mark.parametrize("value", INVALID_COUNTS)
def test_wire_counts_reject_non_integer_and_out_of_range_values(field, maximum, value):
    wire = parse_game(raw_game()).model_dump(by_alias=True)
    wire[field] = value

    with pytest.raises(ValidationError):
        PostseasonGame.model_validate(wire)


@pytest.mark.parametrize(("field", "maximum"), COUNT_LIMITS)
def test_wire_counts_reject_values_above_each_limit(field, maximum):
    wire = parse_game(raw_game()).model_dump(by_alias=True)
    wire[field] = maximum + 1

    with pytest.raises(ValidationError):
        PostseasonGame.model_validate(wire)
