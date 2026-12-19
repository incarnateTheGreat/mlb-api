"""Bounded half-inning outcomes; never feed upstream prose to a model."""

import re
from datetime import datetime

from app.models.game_evidence import InningAppearance, InningRecap, InningSelector
from app.services.game_scoring import MAX_PLAYS, _mapping, _score, _team_name, build_game_snapshot
from app.services.inning_scoring import enrich_inning_scoring

OUTCOME_UNAVAILABLE = "Outcome unavailable"

ORDINALS = dict(zip(
    "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth twentieth".split(),
    range(1, 21),
))
OUTCOMES = {
    "single": "single", "double": "double", "triple": "triple", "home_run": "home run",
    "walk": "walk", "intent_walk": "intentional walk", "hit_by_pitch": "hit by pitch",
    "strikeout": "strikeout", "strikeout_double_play": "strikeout double play",
    "field_out": "field out", "force_out": "force out", "grounded_into_double_play": "grounded into double play",
    "double_play": "double play", "triple_play": "triple play", "field_error": "fielding error",
    "fielders_choice": "fielder's choice", "fielders_choice_out": "fielder's choice out",
    "sac_fly": "sacrifice fly", "sac_bunt": "sacrifice bunt", "catcher_interf": "catcher interference",
}


def parse_inning_selector(query: str, game_id: int) -> InningSelector | None:
    """Only one explicit top/bottom and ordinal; no guessed 'last inning' context."""
    pattern = r"\b(top|bottom)\s+(?:of\s+)?(?:the\s+)?(\d{1,2}(?:st|nd|rd|th)?|" + "|".join(ORDINALS) + r")\b"
    matches = re.findall(pattern, query.lower())
    halves = re.findall(r"\b(?:top|bottom)\b", query.lower())
    if len(matches) != 1 or len(halves) != 1:
        return None
    half, value = matches[0]
    inning = ORDINALS.get(value)
    if inning is None:
        inning = int(re.match(r"\d+", value).group())
    if not 1 <= inning <= 99:
        return None
    # Do not silently take the first half of a requested range.
    if re.search(r"(?:\b(?:through|until|and|or|to)\s+|[-–—]\s*)(?:the\s+)?(?:\d|" + "|".join(ORDINALS) + r")", query.lower()):
        return None
    return InningSelector(game_pk=game_id, inning=inning, half=half)


def _ordered_plays(feed: dict) -> list[dict]:
    plays = _mapping(_mapping(feed.get("liveData")).get("plays")).get("allPlays")
    if not isinstance(plays, list) or not plays or len(plays) > MAX_PLAYS:
        raise ValueError("Missing play list")
    previous = 0
    for index, play in enumerate(plays):
        play = _mapping(play)
        about = _mapping(play.get("about"))
        inning, top = about.get("inning"), about.get("isTopInning")
        if type(play.get("atBatIndex")) is not int or play["atBatIndex"] != index:
            raise ValueError("Noncontiguous play list")
        if type(inning) is not int or not 1 <= inning <= 99 or type(top) is not bool:
            raise ValueError("Missing inning identity")
        order = inning * 2 + (0 if top else 1)
        if order < previous:
            raise ValueError("Unordered play list")
        previous = order
    return plays


def _appearance(play: dict) -> InningAppearance:
    about, result = _mapping(play.get("about")), _mapping(play.get("result"))
    complete = about.get("isComplete") is True
    outs = _mapping(play.get("count")).get("outs")
    batter = _mapping(_mapping(play.get("matchup")).get("batter")).get("fullName")
    event_type = result.get("eventType")
    outcome = OUTCOMES.get(event_type, OUTCOME_UNAVAILABLE) if isinstance(event_type, str) else OUTCOME_UNAVAILABLE
    return InningAppearance(
        at_bat_index=play["atBatIndex"], batter=_team_name(batter, "Batter unavailable"),
        outcome=outcome if complete else "Plate appearance in progress",
        complete=complete, away_score=_score(result.get("awayScore")) if complete else None,
        home_score=_score(result.get("homeScore")) if complete else None,
        outs=outs if type(outs) is int and 0 <= outs <= 3 else None,
    )


def _empty_state(snapshot, selector, linescore: dict) -> str:
    if snapshot.state == "Preview":
        return "not_started"
    if snapshot.inning is None or snapshot.inning_state is None:
        return "unavailable"
    target = selector.inning * 2 + (selector.half == "bottom")
    current = snapshot.inning * 2 + (snapshot.inning_state in {"Bottom", "End"})
    if snapshot.state == "Live" and target > current:
        return "not_started"
    # Only assert an unplayed bottom half when an explicit inning linescore has
    # the top runs recorded and no bottom runs, with a reconciled final feed.
    innings = linescore.get("innings", [])
    for inning in innings if isinstance(innings, list) else []:
        if (_mapping(inning).get("num") == selector.inning and selector.half == "bottom"
                and snapshot.state == "Final" and snapshot.timeline_complete
                and snapshot.inning == selector.inning
                and _score(_mapping(inning.get("away")).get("runs")) is not None
                and "runs" not in _mapping(inning.get("home"))):
            return "not_played"
    return "unavailable"


def build_inning_recap(feed: dict, selector: InningSelector, fetched_at: datetime) -> InningRecap:
    snapshot = build_game_snapshot(feed, selector.game_pk, fetched_at)
    recap = InningRecap(game_id=selector.game_pk, inning=selector.inning, half=selector.half,
                        fetched_at=fetched_at, state="unavailable")
    if snapshot.state == "Preview":
        recap.state, recap.data_complete = "not_started", True
        return recap
    try:
        plays = _ordered_plays(feed)
    except ValueError:
        return recap
    selected = [play for play in plays if play["about"]["inning"] == selector.inning
                and play["about"]["isTopInning"] == (selector.half == "top")]
    if not selected:
        linescore = _mapping(_mapping(feed.get("liveData")).get("linescore"))
        recap.state = _empty_state(snapshot, selector, linescore)
        recap.data_complete = recap.state in {"not_started", "not_played"}
        return recap
    appearances = [_appearance(play) for play in selected]
    recap.appearances = appearances[:30]
    recap.truncated = len(appearances) > 30
    recap.state = _played_state(snapshot, selector, plays, selected, appearances)
    recap.data_complete = (
        recap.state != "unavailable" and not recap.truncated
        and all(_usable(item) for item in appearances)
        and snapshot.timeline_issue in {None, "play_data_truncated"}
    )
    linescore = _mapping(_mapping(feed.get("liveData")).get("linescore"))
    enrich_inning_scoring(recap, plays, selected, linescore)
    return recap


def _usable(item: InningAppearance) -> bool:
    if not item.complete:
        return True
    return (item.outcome != OUTCOME_UNAVAILABLE and item.batter != "Batter unavailable"
            and item.away_score is not None and item.home_score is not None and item.outs is not None)


def _played_state(snapshot, selector, plays, selected, appearances) -> str:
    last = appearances[-1]
    if not all(item.complete for item in appearances[:-1]):
        return "unavailable"
    if not last.complete:
        return "in_progress" if snapshot.state == "Live" and selected[-1] is plays[-1] else "unavailable"
    if snapshot.state == "Unknown":
        return "unavailable"
    if last.outs == 3 or selected[-1] is not plays[-1]:
        return "completed"
    if snapshot.state == "Final" and snapshot.inning == selector.inning:
        return "completed"  # Includes walk-offs with fewer than three outs.
    return "in_progress" if snapshot.state == "Live" else "unavailable"


def render_inning_recap(recap: InningRecap) -> str:
    lines = [f"{recap.half.title()} of inning {recap.inning}: {recap.state.replace('_', ' ')}. "
             f"Game {recap.game_id}. Feed fetched at {recap.fetched_at.isoformat()}."]
    if recap.state == "unavailable":
        lines.append("The feed does not establish a complete recap; missing plays do not mean a scoreless or unplayed inning.")
    if recap.totals is not None:
        total = recap.totals
        lines.append(f"Half-inning runs: {total.runs_scored}. Score (away-home): "
                     f"{total.away_before}-{total.home_before} to {total.away_after}-{total.home_after}.")
    for play in recap.appearances:
        score = f"{play.away_score}-{play.home_score}" if play.away_score is not None and play.home_score is not None else "unavailable"
        lines.append(f"At-bat index {play.at_bat_index}: {play.batter} — {play.outcome}. "
                     f"Score after appearance (away-home): {score}; outs: {play.outs if play.outs is not None else 'unavailable'}.")
        if play.scoring_attribution == "verified" and play.runs_scored:
            lines.append(f"Verified RBI credited to batter: {play.credited_rbi}.")
            lines.extend(f"{runner.runner} scored on {runner.event}; RBI credit: {runner.rbi_credit}."
                         for runner in play.scoring_runners)
    if recap.truncated:
        lines.append("Partial recap: only the first 30 appearances are shown.")
    lines.append("Recorded plate-appearance outcomes only; not a pitch-by-pitch account or an explanation of umpire decisions.")
    return "\n".join(lines)