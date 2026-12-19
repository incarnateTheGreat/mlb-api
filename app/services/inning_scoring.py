"""Calculate half-inning runs and reconcile official RBI/scoring movements."""

from app.models.game_evidence import InningRecap, InningTotals, ScoringRunner
from app.services.game_scoring import _mapping, _score, _team_name

# Deliberately small: unsupported movement causes remain unavailable.
SCORING_EVENTS = {
    "single": "single", "double": "double", "triple": "triple", "home_run": "home run",
    "walk": "walk", "intent_walk": "intentional walk", "hit_by_pitch": "hit by pitch",
    "sac_fly": "sacrifice fly", "sac_bunt": "sacrifice bunt",
    "field_out": "field out", "force_out": "force out", "fielders_choice": "fielder's choice",
    "fielders_choice_out": "fielder's choice out", "grounded_into_double_play": "grounded into double play",
    "error": "error", "field_error": "fielding error", "wild_pitch": "wild pitch",
    "passed_ball": "passed ball", "balk": "balk", "stolen_base_home": "stolen base home",
}


def _scores(play):
    result = _mapping(play.get("result"))
    away, home = _score(result.get("awayScore")), _score(result.get("homeScore"))
    return (away, home) if away is not None and home is not None else None


def _baseline(plays, first, recap):
    index = first["atBatIndex"]
    if index == 0:
        return (0, 0) if recap.inning == 1 and recap.half == "top" else None
    previous = plays[index - 1]
    about = _mapping(previous.get("about"))
    order = about["inning"] * 2 + (not about["isTopInning"])
    target = recap.inning * 2 + (recap.half == "bottom")
    if order != target - 1 or about.get("isComplete") is not True:
        return None
    return _scores(previous)


def _scoring_runner(details, movement, identities, result):
    runner = _mapping(details.get("runner"))
    identity, event, credit = runner.get("id"), details.get("eventType"), details.get("rbi")
    name = _team_name(runner.get("fullName"), "")
    if (type(identity) is not int or identity <= 0 or identity in identities or not name
            or not isinstance(event, str) or event not in SCORING_EVENTS
            or type(credit) is not bool or movement.get("end") != "score"
            or movement.get("isOut") is not False):
        return None
    if credit and event != result.get("eventType"):
        return None
    identities.add(identity)
    return ScoringRunner(runner=name, event=SCORING_EVENTS[event], rbi_credit=credit)


def _verified_runners(play, runs):
    """Require complete movement reconciliation; never infer RBI from score delta."""
    rows = play.get("runners")
    result = _mapping(play.get("result"))
    rbi = result.get("rbi")
    if not isinstance(rows, list) or len(rows) > 100 or type(rbi) is not int or not 0 <= rbi <= min(4, runs):
        return None
    scoring, identities = [], set()
    for row in rows:
        row = _mapping(row)
        details, movement = _mapping(row.get("details")), _mapping(row.get("movement"))
        flag = details.get("isScoringEvent")
        if type(flag) is not bool:
            return None
        if not flag:
            if movement.get("end") == "score" or details.get("rbi") is True:
                return None
            continue
        scoring_runner = _scoring_runner(details, movement, identities, result)
        if scoring_runner is None:
            return None
        scoring.append(scoring_runner)
    if len(scoring) != runs or len(scoring) > 20 or sum(item.rbi_credit for item in scoring) != rbi:
        return None
    return rbi, scoring


def _run_deltas(selected, appearances, baseline, batting):
    before = baseline
    deltas = []
    for play, appearance in zip(selected, appearances):
        if not appearance.complete:
            break
        after = _scores(play)
        if after is None or after[1 - batting] != before[1 - batting] or after[batting] < before[batting]:
            return None
        deltas.append(after[batting] - before[batting])
        before = after
    return deltas, before


def _linescore_agrees(linescore, recap, total, batting):
    innings = linescore.get("innings")
    entries = [row for row in innings if _mapping(row).get("num") == recap.inning] if isinstance(innings, list) else []
    side = "away" if batting == 0 else "home"
    return not entries or (len(entries) == 1 and _score(_mapping(entries[0].get(side)).get("runs")) == total)


def enrich_inning_scoring(recap: InningRecap, plays: list[dict], selected: list[dict], linescore: dict) -> None:
    """Only enrich reconciled, uncapped evidence; unavailable is distinct from zero."""
    if not recap.data_complete or recap.truncated:
        return
    baseline = _baseline(plays, selected[0], recap)
    if baseline is None:
        return
    batting = 0 if recap.half == "top" else 1
    computed = _run_deltas(selected, recap.appearances, baseline, batting)
    if computed is None:
        return
    deltas, before = computed
    total = sum(deltas)
    if recap.state == "completed":
        # A present contradictory/malformed inning line blocks totals and synthesis.
        if not _linescore_agrees(linescore, recap, total, batting):
            recap.data_complete = False
            return
        recap.totals = InningTotals(away_before=baseline[0], home_before=baseline[1],
                                   away_after=before[0], home_after=before[1], runs_scored=total)
    for play, appearance, runs in zip(selected, recap.appearances, deltas):
        appearance.runs_scored = runs
        verified = _verified_runners(play, runs)
        if verified is not None:
            appearance.credited_rbi, appearance.scoring_runners = verified
            appearance.scoring_attribution = "verified"