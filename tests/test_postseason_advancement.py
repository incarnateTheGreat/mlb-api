"""Preview fixtures must mirror confirmed API participants, not bracket indices."""

from copy import deepcopy

import pytest

from app.services.postseason.normalize import connect_series, normalize_postseason
from tests.postseason_helpers import NOW, raw_game, raw_series


def wildcard_source(wins=2):
    return raw_series([
        raw_game(index, number=index, home=111, away=134, round="F", league="AL")
        for index in range(1, wins + 1)
    ], "F", "F-99")


@pytest.mark.parametrize("wins", [1, 2])
@pytest.mark.parametrize("other_division_series", [False, True])
def test_wildcard_with_empty_successor_does_not_guess_destination(wins, other_division_series):
    source = {"series": [wildcard_source(wins)]}
    if other_division_series:
        source["series"].append(raw_series([
            raw_game(3, home=100, away=101, round="D", league="AL", status="Preview"),
        ], "D", "D-1"))

    bracket = normalize_postseason(2026, source, NOW)
    wildcard = next(series for series in bracket.series if series.id == "AL-F-1")
    successors = [series for series in bracket.series if series.round == "D" and series.league == "AL"]

    assert wildcard.winner_id == (111 if wins == 2 else None)
    assert wildcard.next_series_id is None
    assert any(not series.teams and series.placeholder for series in successors)
    assert all(team.id not in (111, 134) for series in successors for team in series.teams)
    assert all(not series.wins for series in successors if not series.teams)


@pytest.mark.parametrize("reverse", [False, True])
def test_completed_wildcard_links_actual_successor_and_preserves_confirmed_data(reverse):
    source = {"series": [
        wildcard_source(),
        raw_series([raw_game(3, home=100, away=101, round="D", league="AL", status="Preview")], "D", "D-99"),
        raw_series([raw_game(4, home=147, away=111, round="D", league="AL", status="Preview")], "D", "D-1"),
    ]}
    if reverse:
        source["series"].reverse()
    original = deepcopy(source)

    bracket = normalize_postseason(2026, source, NOW)
    wildcard = next(series for series in bracket.series if series.id == "AL-F-1")
    successor = next(series for series in bracket.series if series.id == "AL-D-2")

    assert wildcard.winner_id == 111
    assert wildcard.next_series_id == successor.id  # NOT AL-D-1, regardless of source ID/order.
    assert [team.id for team in successor.teams] == [147, 111]
    assert successor.wins == {"147": 0, "111": 0}
    assert successor.winner_id is None
    assert source == original

    successor.teams[1].name = "Confirmed successor name"
    successor.teams[1].seed = 4
    successor.wins["111"] = 1
    confirmed = successor.model_dump()

    connect_series(bracket)

    assert successor.model_dump() == confirmed


@pytest.mark.parametrize(("wins", "winner_id"), [(1, None), (3, 111)])
def test_single_empty_destination_advances_only_confirmed_winner(wins, winner_id):
    source = {"series": [raw_series([
        raw_game(index, number=index, round="D", league="AL") for index in range(1, wins + 1)
    ], "D")]}

    bracket = normalize_postseason(2026, source, NOW)
    division = next(series for series in bracket.series if series.id == "AL-D-1")
    championship = next(series for series in bracket.series if series.id == "AL-L-1")

    assert division.winner_id == winner_id
    assert division.next_series_id == championship.id
    assert [team.id for team in championship.teams] == ([111] if winner_id else [])
    assert championship.wins == ({"111": 0} if winner_id else {})
    assert championship.winner_id is None
    assert championship.games == []


def test_single_destination_never_overwrites_full_confirmed_participants():
    source = {"series": [
        raw_series([raw_game(index, round="D", league="AL") for index in range(1, 4)], "D"),
        raw_series([raw_game(4, round="L", league="AL", home=100, away=101, status="Preview")], "L"),
    ]}

    bracket = normalize_postseason(2026, source, NOW)
    championship = next(series for series in bracket.series if series.id == "AL-L-1")

    assert [team.id for team in championship.teams] == [100, 101]
    assert championship.wins == {"100": 0, "101": 0}
    assert championship.winner_id is None
