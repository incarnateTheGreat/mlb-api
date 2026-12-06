"""Exact, bounded appearance descriptions using recorded facts, never upstream prose."""

from datetime import datetime

from app.models.game_evidence import AppearanceSelector, InningSelector, SelectedAppearance
from app.services.game_scoring import _mapping, build_game_snapshot
from app.services.inning_recap import OUTCOMES, _appearance, _ordered_plays, build_inning_recap
from app.services.appearance_rendering import render_selected_appearance  # Re-export existing public entry point.
from app.services.appearance_walk_off import build_walk_off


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
    if snapshot.timeline_issue in {None, "play_data_truncated"}:
        evidence.score_impact = next((row for row in snapshot.transitions
                                     if row.at_bat_index == selector.at_bat_index), None)
    evidence.walk_off = build_walk_off(feed, snapshot, plays, evidence)
    return evidence