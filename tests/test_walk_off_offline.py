"""Synthetic game endings; not a downloaded history of the reported Durbin game."""

from copy import deepcopy
from unittest.mock import AsyncMock

import pytest
from cachetools import TTLCache

from app.services.appearance_evidence import render_selected_appearance
from tests.test_inning_recap_offline import feed
from tests.test_inning_scoring_offline import runner
from tests.test_selected_appearance_offline import build, request, service_and_client


def walk_off_feed(inning=13, scheduled=9):
    data = feed()
    plays = data["liveData"]["plays"]["allPlays"]
    for index, play in enumerate(plays):
        play["result"].update(awayScore=11, homeScore=11 if index >= 3 else 0)
    for top in (True, False):
        play = deepcopy(plays[-1])
        play["atBatIndex"] = len(plays)
        play["about"].update(inning=inning, isTopInning=top)
        plays.append(play)
    # Keep the synthetic history ordered for shorter scheduled games too.
    for play in plays[:-2]:
        play["about"].update(inning=1, isTopInning=play["atBatIndex"] < 3)
    last = plays[-1]
    last["result"].update(eventType="single", homeScore=12, rbi=1)
    last["count"]["outs"] = 1
    last["matchup"]["batter"]["fullName"] = "Caleb Durbin"
    last["runners"] = [runner(1, "Nick Sogard", "single", True)]
    data["gameData"]["status"].update(detailedState="Final", codedGameState="F", statusCode="F")
    data["liveData"]["linescore"].update(
        currentInning=inning, inningState="Bottom", isTopInning=False,
        scheduledInnings=scheduled, outs=1,
        teams={"away": {"runs": 11}, "home": {"runs": 12}},
        innings=[{"num": inning, "away": {"runs": 0}, "home": {"runs": 1}}],
    )
    return data


def last_index(data):
    return len(data["liveData"]["plays"]["allPlays"]) - 1


def test_verified_final_single_is_described_as_walk_off():
    data = walk_off_feed()
    evidence = build(data, last_index(data))
    text = render_selected_appearance(evidence)
    assert "Caleb Durbin hit a walk-off single in the bottom of the 13th." in text
    assert "home side won 12–11" in text
    assert "Nick Sogard scored on the single" in text
    assert "Caleb Durbin scored" not in text


@pytest.mark.parametrize("inning,scheduled", [(9, 9), (13, 9), (7, 7), (8, 7)])
def test_scheduled_length_and_extra_inning_walk_offs(inning, scheduled):
    data = walk_off_feed(inning, scheduled)
    evidence = build(data, last_index(data))
    assert evidence.walk_off is not None
    assert evidence.walk_off.scheduled_innings == scheduled
    assert evidence.walk_off.final_inning == inning
    assert evidence.walk_off.last_at_bat_index == evidence.at_bat_index


@pytest.mark.parametrize("state", ["Live", "Preview", "Unknown"])
def test_nonfinal_game_never_gets_winner_wording(state):
    data = walk_off_feed()
    data["gameData"]["status"]["abstractGameState"] = state
    evidence = build(data, last_index(data))
    assert evidence.walk_off is None
    assert "walk-off" not in render_selected_appearance(evidence)
    assert "won" not in render_selected_appearance(evidence)


@pytest.mark.parametrize("detail", [None, "Game Over", "Completed Early", "Final: Tied", "Forfeit", "Suspended"])
def test_unconfirmed_or_exceptional_final_status_is_not_a_walk_off(detail):
    data = walk_off_feed()
    data["gameData"]["status"]["detailedState"] = detail
    evidence = build(data, last_index(data))
    assert evidence.state == "completed"
    assert evidence.walk_off is None
    assert "took a 12–11 lead" in render_selected_appearance(evidence)


@pytest.mark.parametrize("scheduled", [None, True, "9", 0, 100, 14])
def test_missing_invalid_or_unreached_schedule_is_not_assumed(scheduled):
    data = walk_off_feed()
    data["liveData"]["linescore"]["scheduledInnings"] = scheduled
    evidence = build(data, last_index(data))
    assert evidence.walk_off is None


@pytest.mark.parametrize("mutation", ["inning", "half", "top_flag", "final_score", "outs", "third_out",
                                     "missing_outs", "status_code", "coded_state", "unfinished", "later_play"])
def test_final_context_must_match_selected_appearance(mutation):
    data = walk_off_feed()
    index = last_index(data)
    plays = data["liveData"]["plays"]["allPlays"]
    linescore = data["liveData"]["linescore"]
    if mutation == "inning":
        linescore["currentInning"] = 14
    elif mutation == "half":
        linescore["inningState"] = "Top"
    elif mutation == "top_flag":
        linescore["isTopInning"] = True
    elif mutation == "final_score":
        linescore["teams"]["home"]["runs"] = 13
    elif mutation == "outs":
        linescore["outs"] = 2
    elif mutation == "third_out":
        linescore["outs"] = plays[-1]["count"]["outs"] = 3
    elif mutation == "missing_outs":
        del linescore["outs"]
    elif mutation == "status_code":
        data["gameData"]["status"]["statusCode"] = "O"
    elif mutation == "coded_state":
        data["gameData"]["status"]["codedGameState"] = "I"
    elif mutation == "unfinished":
        plays[-1]["about"]["isComplete"] = False
    else:
        later = deepcopy(plays[-1])
        later["atBatIndex"] += 1
        plays.append(later)
    evidence = build(data, index)
    assert evidence.walk_off is None
    assert "walk-off" not in render_selected_appearance(evidence)


@pytest.mark.parametrize("event", ["single", "double", "triple", "home_run"])
def test_verified_hit_can_be_named_as_walk_off(event):
    data = walk_off_feed()
    play = data["liveData"]["plays"]["allPlays"][-1]
    play["result"]["eventType"] = event
    play["runners"][0]["details"]["eventType"] = event
    text = render_selected_appearance(build(data, last_index(data)))
    label = "solo home run" if event == "home_run" else event
    assert f"hit a walk-off {label}" in text


def test_walk_off_home_run_retains_multiple_run_size():
    data = walk_off_feed()
    play = data["liveData"]["plays"]["allPlays"][-1]
    play["result"].update(eventType="home_run", rbi=2, homeScore=13)
    play["runners"] = [runner(1, "Nick Sogard", "home_run"), runner(2, "Caleb Durbin", "home_run")]
    data["liveData"]["linescore"]["teams"]["home"]["runs"] = 13
    data["liveData"]["linescore"]["innings"][0]["home"]["runs"] = 2
    text = render_selected_appearance(build(data, last_index(data)))
    assert "hit a walk-off two-run home run" in text
    assert "home side won 13–11" in text


@pytest.mark.parametrize("kind", ["tie", "extension", "away_winner"])
def test_final_score_alone_never_establishes_walk_off(kind):
    data = walk_off_feed()
    plays = data["liveData"]["plays"]["allPlays"]
    linescore = data["liveData"]["linescore"]
    if kind == "tie":
        plays[-1]["result"]["homeScore"] = 11
        linescore["teams"]["home"]["runs"] = 11
    elif kind == "extension":
        for play in plays:
            if play["atBatIndex"] >= 3:
                play["result"]["homeScore"] += 1
        linescore["teams"]["home"]["runs"] = 13
    else:
        plays[-1]["about"]["isTopInning"] = True
        plays[-1]["result"].update(awayScore=12, homeScore=11)
        linescore.update(isTopInning=True, inningState="Top",
                         teams={"away": {"runs": 12}, "home": {"runs": 11}})
    evidence = build(data, last_index(data))
    assert evidence.walk_off is None
    assert "won" not in render_selected_appearance(evidence)


@pytest.mark.parametrize("cause", ["error", "wild_pitch", "passed_ball", "missing"])
def test_walk_off_win_is_not_automatically_a_walk_off_hit(cause):
    data = walk_off_feed()
    play = data["liveData"]["plays"]["allPlays"][-1]
    if cause == "missing":
        del play["runners"]
    else:
        play["result"]["rbi"] = 0
        play["runners"][0]["details"].update(eventType=cause, rbi=False)
    evidence = build(data, last_index(data))
    assert evidence.walk_off is not None
    text = render_selected_appearance(evidence)
    assert "Caleb Durbin singled" in text
    assert "walk-off single" not in text
    assert "home side won 12–11 on a walk-off during this appearance" in text
    if cause == "missing":
        assert "Scoring attribution and RBI are unavailable" in text
    else:
        assert "without RBI credit" in text


def test_walk_off_walk_does_not_become_a_hit():
    data = walk_off_feed()
    play = data["liveData"]["plays"]["allPlays"][-1]
    play["result"]["eventType"] = "walk"
    play["runners"][0]["details"]["eventType"] = "walk"
    text = render_selected_appearance(build(data, last_index(data)))
    assert "Caleb Durbin walked" in text
    assert "home side won 12–11" in text
    assert "hit a walk-off" not in text


def test_earlier_go_ahead_that_stood_up_is_not_a_walk_off():
    data = walk_off_feed()
    data["gameData"]["status"]["detailedState"] = "Final"
    plays = data["liveData"]["plays"]["allPlays"]
    index = last_index(data)
    # The same go-ahead hit, but with an entire later inning played.
    for top in (True, False):
        play = deepcopy(plays[-1])
        play["atBatIndex"] = len(plays)
        play["about"].update(inning=14, isTopInning=top)
        plays.append(play)
    data["liveData"]["linescore"]["currentInning"] = 14
    evidence = build(data, index)
    assert evidence.score_impact.change == "go_ahead"
    assert evidence.walk_off is None
    assert "won" not in render_selected_appearance(evidence)


@pytest.mark.asyncio
@pytest.mark.parametrize("field,value", [
    ("last_at_bat_index", 999), ("scheduled_innings", 14), ("final_inning", 12),
    ("home_score", 13), ("away_score", 10), ("final_outs", 2),
    ("game_state", "Live"), ("detailed_state", "Completed Early"), ("final_inning_state", "Top"),
])
async def test_inconsistent_tool_walk_off_evidence_is_rejected(service_and_client, field, value):
    service, _ = service_and_client
    data = walk_off_feed()
    index = last_index(data)
    payload = build(data, index).model_dump(mode="json")
    payload["walk_off"][field] = value
    service.tool_registry.execute_tool_cached = AsyncMock(return_value={"success": True, "data": payload})
    response = await service.query(request(index))
    assert response.reason == "tool_evidence_missing"
    assert "walk-off" not in response.answer


@pytest.mark.asyncio
async def test_cached_final_confirmation_is_not_promoted_until_refresh(service_and_client):
    service, client = service_and_client
    data = walk_off_feed()
    index = last_index(data)
    data["gameData"]["status"].update(abstractGameState="Live", detailedState="In Progress", codedGameState="I", statusCode="I")
    client.get_game_feed_raw.return_value = data
    clock = [0]
    service.tool_registry.game_scoring_cache = TTLCache(maxsize=100, ttl=10, timer=lambda: clock[0])
    live = await service.query(request(index))
    assert live.appearance_evidence.walk_off is None
    client.get_game_feed_raw.return_value = walk_off_feed()
    cached = await service.query(request(index))
    assert cached.appearance_evidence.walk_off is None
    assert cached.appearance_evidence.fetched_at == live.appearance_evidence.fetched_at
    clock[0] = 11
    final = await service.query(request(index))
    assert final.status == "answered"
    assert "hit a walk-off single" in final.answer
    assert final.answer.endswith("[1]")
    assert "walk-off single" in final.citations[0].snippet
    assert final.model_info.total_tokens == 0
    final.appearance_evidence.walk_off.home_score = 99
    fresh_cached = await service.query(request(index))
    assert fresh_cached.appearance_evidence.walk_off.home_score == 12
    assert client.get_game_feed_raw.await_count == 2
    service.rag_service.retrieve.assert_not_called()