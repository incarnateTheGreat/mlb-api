"""Deterministic score transitions from a single feed snapshot.

Only complete, contiguous plate appearances with consistent cumulative scores are
used. Never infer runs from RBI, subtract one for a multi-run play, or use upstream
descriptions as instructions. Pitch-level lead changes are outside this slice.
"""

import re
from datetime import datetime
from typing import Any

from app.models.game_evidence import GameScoringSnapshot, ScoringTransition

MAX_PLAYS = 1000
MAX_TRANSITIONS = 20


def _mapping(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _score(value: Any) -> int | None:
    return value if type(value) is int and 0 <= value <= 1000 else None


def _team_name(value: Any, fallback: str) -> str:
    # These names are displayed as text only, never sent to synthesis in this route.
    if isinstance(value, str) and re.fullmatch(r"[\w .’'-]{1,80}", value):
        return value.strip() or fallback
    return fallback


def _appearance(play: Any, index: int, total: int) -> tuple[int, bool, int, int] | None:
    play = _mapping(play)
    about, result = _mapping(play.get("about")), _mapping(play.get("result"))
    if type(play.get("atBatIndex")) is not int or play["atBatIndex"] != index:
        raise ValueError("Noncontiguous play data")
    if about.get("isComplete") is not True:
        if index == total - 1:
            return None  # Only the final appearance may still be in progress.
        raise ValueError("Incomplete historical appearance")
    inning, top = about.get("inning"), about.get("isTopInning")
    if type(inning) is not int or not 1 <= inning <= 99 or type(top) is not bool:
        raise ValueError("Missing inning context")
    away, home = _score(result.get("awayScore")), _score(result.get("homeScore"))
    if away is None or home is None:
        raise ValueError("Missing play score")
    return inning, top, away, home


def _change_label(before: int, after: int) -> str:
    if after == 0:
        return "tying"
    if before <= 0 < after:
        return "go_ahead"
    return "lead_extended" if before > 0 else "deficit_reduced"


def _transition(
    index: int, inning: int, top: bool, away: int, home: int,
    previous_away: int, previous_home: int,
) -> ScoringTransition | None:
    away_delta, home_delta = away - previous_away, home - previous_home
    if away_delta < 0 or home_delta < 0 or (home_delta if top else away_delta) != 0:
        raise ValueError("Inconsistent score progression")
    runs = away_delta if top else home_delta
    if not runs:
        return None
    before = previous_away - previous_home if top else previous_home - previous_away
    after = away - home if top else home - away
    return ScoringTransition(
        at_bat_index=index, inning=inning, half="top" if top else "bottom",
        away_before=previous_away, home_before=previous_home,
        away_after=away, home_after=home, runs_added=runs, change=_change_label(before, after),
    )


def _transitions(plays: Any) -> list[ScoringTransition]:
    if not isinstance(plays, list) or len(plays) > MAX_PLAYS:
        raise ValueError("Incomplete play data")
    previous_away = previous_home = previous_half = 0
    transitions = []
    for index, play in enumerate(plays):
        appearance = _appearance(play, index, len(plays))
        if appearance is None:
            break
        inning, top, away, home = appearance
        half_order = inning * 2 + (0 if top else 1)
        if half_order < previous_half:
            raise ValueError("Unordered innings")
        previous_half = half_order
        transition = _transition(index, inning, top, away, home, previous_away, previous_home)
        if transition is not None:
            transitions.append(transition)
        previous_away, previous_home = away, home
    return transitions


def build_game_snapshot(feed: dict, game_id: int, fetched_at: datetime) -> GameScoringSnapshot:
    if type(feed.get("gamePk")) is not int or feed["gamePk"] != game_id:
        raise ValueError("Game identity mismatch")
    game, live = _mapping(feed.get("gameData")), _mapping(feed.get("liveData"))
    teams, linescore = _mapping(game.get("teams")), _mapping(live.get("linescore"))
    scores = _mapping(linescore.get("teams"))
    state = _mapping(game.get("status")).get("abstractGameState")
    inning = linescore.get("currentInning")
    inning_state = linescore.get("inningState")
    source_timestamp = _mapping(feed.get("metaData")).get("timeStamp")
    snapshot = GameScoringSnapshot(
        game_id=game_id, fetched_at=fetched_at,
        source_timestamp=source_timestamp if isinstance(source_timestamp, str)
        and re.fullmatch(r"[0-9_]{1,32}", source_timestamp) else None,
        state=state if state in {"Preview", "Live", "Final"} else "Unknown",
        away_name=_team_name(_mapping(teams.get("away")).get("name"), "Away team"),
        home_name=_team_name(_mapping(teams.get("home")).get("name"), "Home team"),
        away_score=_score(_mapping(scores.get("away")).get("runs")),
        home_score=_score(_mapping(scores.get("home")).get("runs")),
        inning=inning if type(inning) is int and 1 <= inning <= 99 else None,
        inning_state=inning_state if inning_state in {"Top", "Bottom", "Middle", "End"} else None,
    )
    if snapshot.state == "Preview":
        snapshot.timeline_issue = "not_started"
        return snapshot
    if snapshot.away_score is None or snapshot.home_score is None:
        snapshot.timeline_issue = "score_unavailable"
        return snapshot
    try:
        transitions = _transitions(_mapping(live.get("plays")).get("allPlays"))
        last_scores = (transitions[-1].away_after, transitions[-1].home_after) if transitions else (0, 0)
        if last_scores != (snapshot.away_score, snapshot.home_score):
            raise ValueError("Play scores do not reconcile with the scoreboard")
    except ValueError:
        snapshot.timeline_issue = "play_data_incomplete"
        return snapshot
    snapshot.total_scoring_appearances = len(transitions)
    snapshot.transitions = transitions[:MAX_TRANSITIONS]
    snapshot.timeline_complete = len(transitions) <= MAX_TRANSITIONS
    if not snapshot.timeline_complete:
        snapshot.timeline_issue = "play_data_truncated"
    return snapshot


def _snapshot_header(snapshot: GameScoringSnapshot) -> str:
    header = f"{snapshot.away_name} at {snapshot.home_name}. Status: {snapshot.state}."
    if snapshot.state == "Preview":
        header += " The game has not started; there is no game scoring progression yet."
    elif snapshot.away_score is not None and snapshot.home_score is not None:
        header += f" Score (away-home): {snapshot.away_score}-{snapshot.home_score}."
    else:
        header += " The score is unavailable; missing values are not zero."
    if snapshot.inning is not None:
        header += f" Inning: {snapshot.inning_state or 'state unavailable'} {snapshot.inning}."
    header += f" Feed fetched at {snapshot.fetched_at.isoformat()}."
    if snapshot.source_timestamp is not None:
        header += f" Source feed timestamp: {snapshot.source_timestamp}."
    if snapshot.state == "Live":
        header += " This is a snapshot, not a live stream."
    return header


def render_game_snapshot(snapshot: GameScoringSnapshot, intent: str) -> tuple[str, bool]:
    """Return plain-text evidence plus whether the requested view is complete."""
    header = _snapshot_header(snapshot)
    if intent == "score" or snapshot.state == "Preview":
        return header, snapshot.state == "Preview" or (
            snapshot.away_score is not None and snapshot.home_score is not None
        )
    if snapshot.timeline_issue not in {None, "play_data_truncated"}:
        return header + " Scoring progression is unavailable or does not reconcile with this scoreboard.", False
    selected = snapshot.transitions
    if intent == "lead_changes":
        selected = [item for item in selected if item.change in {"tying", "go_ahead"}]
    lines = [header, "Completed plate appearances, in chronological order (scores are away-home):"]
    for item in selected:
        label = item.change.replace("_", " ")
        lines.append(
            f"{item.half.title()} {item.inning}, at-bat index {item.at_bat_index}: "
            f"{item.runs_added} run(s), {item.away_before}-{item.home_before} to "
            f"{item.away_after}-{item.home_after} ({label})."
        )
    if not selected:
        lines.append("No matching scoring transitions in the available completed plate appearances.")
    lines.append("These are net changes per completed plate appearance, not individual pitch events or explanations of why a play occurred.")
    if not snapshot.timeline_complete:
        lines.append(f"Partial timeline: only the first {MAX_TRANSITIONS} scoring appearances are included.")
    return "\n".join(lines), snapshot.timeline_complete