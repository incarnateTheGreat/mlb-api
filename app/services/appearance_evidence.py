"""Exact, bounded appearance descriptions using recorded facts, never upstream prose."""

from datetime import datetime

from app.models.game_evidence import AppearanceSelector, InningSelector, SelectedAppearance
from app.services.game_scoring import _mapping, build_game_snapshot
from app.services.inning_recap import OUTCOMES, _appearance, _ordered_plays, build_inning_recap


def build_selected_appearance(feed: dict, selector: AppearanceSelector, fetched_at: datetime) -> SelectedAppearance:
    snapshot = build_game_snapshot(feed, selector.game_pk, fetched_at)
    evidence = SelectedAppearance(
        game_id=selector.game_pk, at_bat_index=selector.at_bat_index,
        fetched_at=fetched_at, source_timestamp=snapshot.source_timestamp,
    )
    if snapshot.state not in {"Live", "Final"}:
        return evidence
    try:
        plays = _ordered_plays(feed)
    except ValueError:
        return evidence
    if selector.at_bat_index >= len(plays):
        return evidence
    # A completed later entry cannot repair an unfinished historical entry.
    if any(play["about"].get("isComplete") is not True for play in plays[:-1]):
        return evidence
    play = plays[selector.at_bat_index]
    evidence.inning = play["about"]["inning"]
    evidence.half = "top" if play["about"]["isTopInning"] else "bottom"
    if play["about"].get("isComplete") is not True:
        evidence.state = "in_progress" if snapshot.state == "Live" else "unavailable"
        return evidence
    item = _appearance(play)
    event_type = _mapping(play.get("result")).get("eventType")
    if not isinstance(event_type, str) or event_type not in OUTCOMES:
        return evidence
    evidence.state, evidence.event_type = "completed", event_type
    # Reuse existing reconciliation. Never attribute RBI from a score delta.
    recap = build_inning_recap(feed, InningSelector(
        game_pk=selector.game_pk, inning=evidence.inning, half=evidence.half,
    ), fetched_at)
    if recap.data_complete and not recap.truncated:
        item = next((row for row in recap.appearances if row.at_bat_index == selector.at_bat_index), item)
    evidence.appearance = item
    return evidence


def render_selected_appearance(evidence: SelectedAppearance) -> str:
    header = (f"Game {evidence.game_id}, appearance {evidence.at_bat_index}. "
              f"Feed fetched at {evidence.fetched_at.isoformat()}.")
    if evidence.state != "completed" or evidence.appearance is None:
        message = ("This plate appearance is still in progress; no completed outcome is established."
                   if evidence.state == "in_progress" else
                   "The feed does not establish a supported completed outcome for this exact selection.")
        return f"{header}\n{message}"
    item = evidence.appearance
    lines = [header, f"{evidence.half.title()} of inning {evidence.inning}: "
             f"the feed records {item.outcome} for {item.batter}."]
    if item.runs_scored is not None:
        lines.append(f"Runs scored during this appearance: {item.runs_scored}.")
    if item.scoring_attribution == "verified":
        lines.append(f"RBI credited to the batter: {item.credited_rbi}.")
        lines.extend(f"{runner.runner} scored on {runner.event}; "
                     f"RBI credit: {'yes' if runner.rbi_credit else 'no'}." for runner in item.scoring_runners)
    elif item.runs_scored:
        lines.append("Scoring attribution and RBI are unavailable; the score change alone does not establish their cause.")
    if evidence.event_type in {"strikeout", "strikeout_double_play"}:
        lines.append("This evidence does not establish whether the batter was retired or reached safely, "
                     "or whether the third strike was swinging, called, or legally caught.")
    lines.append("Recorded outcome only; specific out mechanisms and umpire reasoning are not established.")
    return "\n".join(lines)