"""Synthetic scoring histories, including the reported ninth-inning tying homer.

These are deliberately constructed fixtures, not downloaded or certified live feeds.
"""

from copy import deepcopy
from unittest.mock import AsyncMock

import pytest

from app.services.appearance_evidence import render_selected_appearance
from tests.test_inning_recap_offline import feed
from tests.test_inning_scoring_offline import runner
from tests.test_selected_appearance_offline import build, request, service_and_client


def homer_feed(away=2, home_before=0, runs=2):
    data = feed()
    plays = data["liveData"]["plays"]["allPlays"]
    for index, play in enumerate(plays):
        play["result"].update(awayScore=away, homeScore=home_before if index >= 3 else 0)
    while len(plays) < 70:
        play = deepcopy(plays[-1])
        play["atBatIndex"] = len(plays)
        plays.append(play)
    selected = plays[69]
    selected["matchup"]["batter"]["fullName"] = "Alex Bregman"
    selected["result"].update(eventType="home_run", homeScore=home_before + runs, rbi=runs)
    names = ["Alex Bregman", "Pete Crow-Armstrong", "Third Runner", "Fourth Runner"]
    selected["runners"] = [runner(i + 1, name, "home_run") for i, name in enumerate(names[:runs])]
    selected["count"]["outs"] = 2
    # A later result must not leak into the selected ninth-inning description.
    for inning, top in [(10, True), (10, False), (11, True), (11, False)]:
        play = deepcopy(selected)
        play["atBatIndex"] = len(plays)
        play["about"].update(inning=inning, isTopInning=top)
        play["result"].update(eventType="single", homeScore=home_before + runs + (inning == 11 and not top))
        plays.append(play)
    data["liveData"]["linescore"].update(currentInning=11)
    data["liveData"]["linescore"]["teams"] = {"away": {"runs": away}, "home": {"runs": home_before + runs + 1}}
    data["liveData"]["linescore"]["innings"][0]["home"]["runs"] = runs
    return data


def test_reported_tying_homer_is_readable_and_not_a_game_result():
    evidence = build(homer_feed(), 69)
    assert evidence.score_impact.change == "tying"
    assert (evidence.score_impact.away_before, evidence.score_impact.home_before) == (2, 0)
    text = render_selected_appearance(evidence)
    assert text == (
        "Alex Bregman hit a two-run home run in the bottom of the ninth. "
        "During this appearance, the home side tied the game at 2–2. "
        "The batter was credited with 2 RBI. "
        "Alex Bregman and Pete Crow-Armstrong scored on the home run."
    )
    for unsupported in ("walk-off", "won", "11th", "3–2", "umpire", "retirement", "Feed fetched", "Game "):
        assert unsupported not in text
    assert evidence.fetched_at is not None


@pytest.mark.parametrize("away,before,runs,change,phrase", [
    (1, 0, 1, "tying", "tied the game at 1–1"),
    (1, 0, 2, "go_ahead", "took a 2–1 lead"),
    (1, 2, 1, "lead_extended", "extended its lead to 3–1"),
    (4, 0, 2, "deficit_reduced", "cut its deficit to 4–2"),
    (0, 0, 1, "go_ahead", "took a 1–0 lead"),
])
@pytest.mark.parametrize("half", ["top", "bottom"])
def test_score_impact_for_both_sides(away, before, runs, change, phrase, half):
    data = homer_feed(away, before, runs)
    selected_index = 69
    if half == "top":
        selected = data["liveData"]["plays"]["allPlays"][69]
        plays = [deepcopy(selected) for _ in range(3)]
        for index, (inning, top, a_score, h_score) in enumerate([
            (1, True, before, 0), (1, False, before, away), (2, True, before + runs, away),
        ]):
            plays[index].update(atBatIndex=index)
            plays[index]["about"].update(inning=inning, isTopInning=top)
            plays[index]["result"].update(awayScore=a_score, homeScore=h_score)
        data["liveData"]["plays"]["allPlays"] = plays
        data["liveData"]["linescore"].update(
            currentInning=2, inningState="Top", teams={"away": {"runs": before + runs}, "home": {"runs": away}},
            innings=[{"num": 2, "away": {"runs": runs}, "home": {"runs": 0}}],
        )
        selected_index = 2
    evidence = build(data, selected_index)
    assert evidence.score_impact.change == change
    text = render_selected_appearance(evidence)
    assert phrase in text
    assert f"the {'away' if half == 'top' else 'home'} side" in text


@pytest.mark.parametrize("runs,label", [(1, "solo"), (2, "two-run"), (3, "three-run"), (4, "four-run")])
def test_home_run_size_requires_reconciled_scoring(runs, label):
    text = render_selected_appearance(build(homer_feed(away=runs, runs=runs), 69))
    assert f"hit a {label} home run" in text


@pytest.mark.parametrize("mutation", ["missing_runners", "error", "rbi", "duplicate"])
def test_mixed_or_unverified_runs_do_not_size_the_hit(mutation):
    data = homer_feed()
    play = data["liveData"]["plays"]["allPlays"][69]
    if mutation == "missing_runners":
        del play["runners"]
    elif mutation == "error":
        play["result"]["rbi"] = 1
        play["runners"][1]["details"].update(eventType="error", rbi=False)
    elif mutation == "rbi":
        play["result"]["rbi"] = 0
    else:
        play["runners"][1]["details"]["runner"]["id"] = 1
    evidence = build(data, 69)
    text = render_selected_appearance(evidence)
    assert "hit a home run" in text
    assert "two-run home run" not in text
    assert "During this appearance, the home side tied the game at 2–2" in text
    if mutation == "error":
        assert "scored on an error, without RBI credit" in text
    else:
        assert "Scoring attribution and RBI are unavailable" in text


@pytest.mark.parametrize("mutation", ["missing_before", "decreasing", "other_side", "scoreboard"])
def test_bad_score_history_omits_impact_not_recorded_outcome(mutation):
    data = homer_feed()
    plays = data["liveData"]["plays"]["allPlays"]
    if mutation == "missing_before":
        del plays[68]["result"]["homeScore"]
    elif mutation == "decreasing":
        plays[68]["result"]["homeScore"] = 3
    elif mutation == "other_side":
        plays[69]["result"]["awayScore"] += 1
    else:
        data["liveData"]["linescore"]["teams"]["home"]["runs"] = 99
    evidence = build(data, 69)
    assert evidence.score_impact is None
    text = render_selected_appearance(evidence)
    assert "hit a home run" in text
    assert "tied the game" not in text


def test_transition_cap_does_not_guess_impact():
    data = homer_feed()
    plays = data["liveData"]["plays"]["allPlays"]
    for index, play in enumerate(plays):
        play["about"].update(inning=1, isTopInning=False)
        play["result"].update(awayScore=0, homeScore=index + 1)
    data["liveData"]["linescore"]["teams"] = {"away": {"runs": 0}, "home": {"runs": len(plays)}}
    assert build(data, 69).score_impact is None
    assert build(data, 0).score_impact is not None


@pytest.mark.asyncio
@pytest.mark.parametrize("mutation", ["index", "half", "after", "runs", "label", "nonbatting_score"])
async def test_invalid_tool_transition_is_rejected(service_and_client, mutation):
    service, _ = service_and_client
    payload = build(homer_feed(), 69).model_dump(mode="json")
    impact = payload["score_impact"]
    field, value = {"index": ("at_bat_index", 68), "half": ("half", "top"),
                    "after": ("home_after", 3), "runs": ("runs_added", 3),
                    "label": ("change", "go_ahead"), "nonbatting_score": ("away_before", 1)}[mutation]
    impact[field] = value
    service.tool_registry.execute_tool_cached = AsyncMock(return_value={"success": True, "data": payload})
    response = await service.query(request(69))
    assert response.reason == "tool_evidence_missing"


@pytest.mark.asyncio
async def test_cited_description_and_cached_impact(service_and_client):
    service, client = service_and_client
    client.get_game_feed_raw.return_value = homer_feed()
    response = await service.query(request(69))
    assert response.status == "answered"
    assert response.answer.endswith("[1]")
    assert "two-run home run" in response.citations[0].snippet
    assert response.model_info.total_tokens == 0
    impact = response.appearance_evidence.score_impact.model_dump()
    response.appearance_evidence.score_impact.home_before = 9
    cached = await service.query(request(69))
    assert cached.appearance_evidence.score_impact.model_dump() == impact
    client.get_game_feed_raw.assert_awaited_once()
    service.rag_service.retrieve.assert_not_called()


def test_scoreless_appearance_does_not_claim_it_tied_existing_score():
    data = homer_feed()
    play = data["liveData"]["plays"]["allPlays"][70]
    play["result"]["eventType"] = "walk"
    evidence = build(data, 70)
    assert evidence.score_impact is None
    text = render_selected_appearance(evidence)
    assert "walked" in text
    assert "tied the game" not in text
    assert "umpire" not in text


@pytest.mark.asyncio
async def test_correction_refresh_changes_impact_and_wording(service_and_client):
    from cachetools import TTLCache

    service, client = service_and_client
    clock = [0]
    service.tool_registry.game_scoring_cache = TTLCache(maxsize=100, ttl=10, timer=lambda: clock[0])
    client.get_game_feed_raw.return_value = homer_feed()
    first = await service.query(request(69))
    assert "tied the game at 2–2" in first.answer
    client.get_game_feed_raw.return_value = homer_feed(away=1)
    cached = await service.query(request(69))
    assert cached.answer == first.answer
    assert cached.appearance_evidence.fetched_at == first.appearance_evidence.fetched_at
    clock[0] = 11
    refreshed = await service.query(request(69))
    assert refreshed.appearance_evidence.score_impact.change == "go_ahead"
    assert "took a 2–1 lead" in refreshed.answer
    assert "tied the game" not in refreshed.answer
    assert client.get_game_feed_raw.await_count == 2