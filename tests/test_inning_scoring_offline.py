"""Pure feed fixtures for pre-inning baselines and official scoring attribution."""

from copy import deepcopy
import json

import pytest

from app.models.analysis import CopilotContext, CopilotRequest
from tests.test_inning_recap_offline import build, feed, GAME, service_and_client


def runner(identity=1, name="Coby Mayo", event="triple", credit=True):
    return {"movement": {"end": "score", "isOut": False},
            "details": {"runner": {"id": identity, "fullName": name},
                        "eventType": event, "isScoringEvent": True, "rbi": credit}}


def scoring_feed():
    data = feed()
    plays = data["liveData"]["plays"]["allPlays"]
    for index, play in enumerate(plays):
        play["result"].update(awayScore=5, homeScore=1 if index >= 3 else 0)
    # The first PA scores: starting from its POST-score would undercount.
    for score, play in zip((2, 2, 3), plays[-3:]):
        play["result"].update(homeScore=score, eventType="triple", rbi=0)
        play["runners"] = []
    for play in (plays[-3], plays[-1]):
        play["result"]["rbi"] = 1
        play["runners"] = [runner()]
    data["liveData"]["linescore"]["teams"] = {"away": {"runs": 5}, "home": {"runs": 3}}
    data["liveData"]["linescore"]["innings"][0]["home"]["runs"] = 2
    return data


def test_totals_include_scoring_on_first_appearance():
    recap = build(scoring_feed())
    assert recap.totals.model_dump() == {"away_before": 5, "home_before": 1,
                                        "away_after": 5, "home_after": 3, "runs_scored": 2}
    assert [item.runs_scored for item in recap.appearances] == [1, 0, 1]
    assert recap.appearances[0].credited_rbi == 1
    assert recap.appearances[0].scoring_runners[0].runner == "Coby Mayo"


def test_top_first_uses_explicit_game_start_zero_baseline():
    recap = build(feed(), inning=1, half="top")
    assert recap.totals.away_before == recap.totals.home_before == 0
    assert recap.totals.runs_scored == 1


def test_scoreless_half_has_zero_not_missing_total():
    recap = build()
    assert recap.totals.runs_scored == 0
    assert recap.appearances[0].credited_rbi is None  # Fixture has no official RBI.


@pytest.mark.parametrize("mutation", ["missing_baseline", "unfinished_baseline", "gap", "scoreboard", "cap", "linescore"])
def test_unreconciled_evidence_has_no_total(mutation):
    data = scoring_feed()
    plays = data["liveData"]["plays"]["allPlays"]
    if mutation == "missing_baseline":
        del plays[-4]["result"]["homeScore"]
    elif mutation == "unfinished_baseline":
        plays[-4]["about"]["isComplete"] = False
    elif mutation == "gap":
        del plays[-4]
    elif mutation == "scoreboard":
        data["liveData"]["linescore"]["teams"]["home"]["runs"] = 99
    elif mutation == "linescore":
        data["liveData"]["linescore"]["innings"][0]["home"]["runs"] = 99
    else:
        for _ in range(31):
            play = deepcopy(plays[-1])
            play["atBatIndex"] = len(plays)
            plays.append(play)
    recap = build(data)
    assert recap.totals is None
    assert not recap.data_complete


def test_live_unfinished_half_never_gets_final_total():
    data = scoring_feed()
    data["gameData"]["status"]["abstractGameState"] = "Live"
    data["liveData"]["plays"]["allPlays"][-1]["about"]["isComplete"] = False
    data["liveData"]["linescore"]["teams"]["home"]["runs"] = 2
    recap = build(data)
    assert recap.totals is None
    assert recap.appearances[-1].runs_scored is None
    assert recap.appearances[-1].credited_rbi is None
    assert recap.appearances[0].runs_scored == 1


@pytest.mark.parametrize("mutation", ["missing", "duplicate", "rbi_mismatch", "boolean_rbi", "out",
                                     "event_mismatch", "unknown_event", "unsafe_name", "missing_flag", "false_flag"])
def test_unverified_attribution_does_not_destroy_valid_totals(mutation):
    data = scoring_feed()
    play = data["liveData"]["plays"]["allPlays"][-3]
    row = play["runners"][0]
    if mutation == "missing":
        del play["runners"]
    elif mutation == "duplicate":
        play["runners"].append(deepcopy(row))
    elif mutation == "rbi_mismatch":
        play["result"]["rbi"] = 0
    elif mutation == "boolean_rbi":
        play["result"]["rbi"] = True
    elif mutation == "out":
        row["movement"]["isOut"] = True
    elif mutation == "event_mismatch":
        row["details"]["eventType"] = "single"
    elif mutation == "unknown_event":
        row["details"]["eventType"] = "invented"
    elif mutation == "unsafe_name":
        row["details"]["runner"]["fullName"] = "<script>unsafe</script>"
    elif mutation == "missing_flag":
        del row["details"]["isScoringEvent"]
    else:
        row["details"]["isScoringEvent"] = False
    recap = build(data)
    assert recap.data_complete
    assert recap.totals.runs_scored == 2
    assert recap.appearances[0].runs_scored == 1
    assert recap.appearances[0].credited_rbi is None
    assert recap.appearances[0].scoring_runners == []
    assert recap.appearances[0].scoring_attribution == "unavailable"


@pytest.mark.parametrize("event", ["wild_pitch", "passed_ball", "error", "balk"])
def test_non_rbi_run_is_not_credited_to_batter(event):
    data = scoring_feed()
    play = data["liveData"]["plays"]["allPlays"][-3]
    play["result"]["rbi"] = 0
    play["runners"] = [runner(event=event, credit=False)]
    item = build(data).appearances[0]
    assert item.runs_scored == 1
    assert item.credited_rbi == 0
    assert item.scoring_attribution == "verified"
    assert item.scoring_runners[0].rbi_credit is False


def test_mixed_rbi_and_non_rbi_runs_reconcile_separately():
    data = scoring_feed()
    plays = data["liveData"]["plays"]["allPlays"]
    for play in plays[-3:]:
        play["result"]["homeScore"] += 1
    plays[-3]["runners"].append(runner(2, "Other Runner", "error", False))
    data["liveData"]["linescore"]["teams"]["home"]["runs"] = 4
    data["liveData"]["linescore"]["innings"][0]["home"]["runs"] = 3
    recap = build(data)
    assert recap.totals.runs_scored == 3
    assert recap.appearances[0].runs_scored == 2
    assert recap.appearances[0].credited_rbi == 1
    assert len(recap.appearances[0].scoring_runners) == 2


@pytest.mark.parametrize("event", ["single", "double", "triple", "home_run", "walk", "hit_by_pitch", "sac_fly"])
def test_official_rbi_is_verified_for_supported_outcomes(event):
    data = scoring_feed()
    play = data["liveData"]["plays"]["allPlays"][-3]
    play["result"]["eventType"] = event
    play["runners"] = [runner(event=event)]
    assert build(data).appearances[0].credited_rbi == 1


def test_multirun_hit_requires_distinct_scoring_runners():
    data = scoring_feed()
    plays = data["liveData"]["plays"]["allPlays"]
    for play in plays[-3:]:
        play["result"]["homeScore"] += 1
    plays[-3]["result"]["rbi"] = 2
    plays[-3]["runners"].append(runner(2, "Other Runner"))
    data["liveData"]["linescore"]["teams"]["home"]["runs"] = 4
    data["liveData"]["linescore"]["innings"][0]["home"]["runs"] = 3
    assert build(data).appearances[0].credited_rbi == 2
    plays[-3]["runners"][1]["details"]["runner"]["id"] = 1
    assert build(data).appearances[0].credited_rbi is None


@pytest.mark.asyncio
async def test_llm_receives_calculated_totals_and_verified_attribution(service_and_client):
    service, client = service_and_client
    client.get_game_feed_raw.return_value = scoring_feed()
    await service.query(CopilotRequest(query="bottom ninth", context=CopilotContext(game_pk=GAME)))
    payload = json.loads(service.client.messages.create.call_args.kwargs["messages"][0]["content"])
    evidence = json.loads(payload["evidence"][0]["content"])
    assert evidence["totals"]["runs_scored"] == 2
    assert evidence["appearances"][0]["credited_rbi"] == 1
    assert evidence["appearances"][0]["scoring_runners"] == [
        {"runner": "Coby Mayo", "event": "triple", "rbi_credit": True}]
    assert "description" not in payload["evidence"][0]["content"]