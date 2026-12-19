"""Conservative final-game confirmation, separate from who caused the winning run."""

from pydantic import ValidationError

from app.models.game_evidence import GameScoringSnapshot, SelectedAppearance, WalkOffEvidence
from app.services.game_scoring import _mapping


def walk_off_matches(evidence: SelectedAppearance, ending: WalkOffEvidence) -> bool:
    """Cross-check the retained final-game context, including on cached tool responses."""
    item, impact = evidence.appearance, evidence.score_impact
    if evidence.state != "completed" or item is None or impact is None:
        return False
    identity_matches = (
        ending.last_at_bat_index == evidence.at_bat_index == item.at_bat_index == impact.at_bat_index
        and ending.final_inning == evidence.inning == impact.inning
        and evidence.half == impact.half == "bottom"
    )
    scores_match = (
        (ending.away_score, ending.home_score) == (impact.away_after, impact.home_after)
        == (item.away_score, item.home_score)
    )
    return bool(
        identity_matches and scores_match and item.complete
        and ending.final_inning >= ending.scheduled_innings
        and ending.final_outs == item.outs
        and impact.change == "go_ahead"
        and impact.home_before <= impact.away_before
        and ending.home_score > ending.away_score
    )


def build_walk_off(
    feed: dict, snapshot: GameScoringSnapshot, plays: list[dict], evidence: SelectedAppearance,
) -> WalkOffEvidence | None:
    """Missing/exceptional final status or schedule metadata means no walk-off claim.

    Do not default to nine innings: historical scheduled seven-inning games exist.
    The original validated play list (not a filtered scoring list) establishes last.
    """
    status = _mapping(_mapping(feed.get("gameData")).get("status"))
    linescore = _mapping(_mapping(feed.get("liveData")).get("linescore"))
    if any(status[key] != "F" for key in ("codedGameState", "statusCode") if key in status):
        return None
    if "isTopInning" in linescore and linescore["isTopInning"] is not False:
        return None
    try:
        ending = WalkOffEvidence(
            game_state=snapshot.state, detailed_state=status.get("detailedState"),
            last_at_bat_index=plays[-1]["atBatIndex"],
            scheduled_innings=linescore.get("scheduledInnings"),
            final_inning=snapshot.inning, final_inning_state=snapshot.inning_state,
            final_outs=linescore.get("outs"),
            away_score=snapshot.away_score, home_score=snapshot.home_score,
        )
    except ValidationError:
        return None
    return ending if walk_off_matches(evidence, ending) else None