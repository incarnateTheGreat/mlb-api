"""Policy-gated selected-appearance descriptions; no generative synthesis or RAG."""

import json
import time

from app.models.analysis import Citation, ToolCall
from app.models.game_evidence import AppearanceSelector, SelectedAppearance
from app.services.appearance_evidence import render_selected_appearance
from app.services.appearance_walk_off import walk_off_matches
from app.services.inning_recap import OUTCOMES
from app.services.game_scoring import _transition
from app.services.tools import ToolType


def _impact_matches(evidence: SelectedAppearance) -> bool:
    impact, item = evidence.score_impact, evidence.appearance
    if impact is None:
        return True
    if item is None or (impact.at_bat_index, impact.inning, impact.half) != (
        evidence.at_bat_index, evidence.inning, evidence.half,
    ):
        return False
    if (impact.away_after, impact.home_after) != (item.away_score, item.home_score):
        return False
    if item.runs_scored is not None and item.runs_scored != impact.runs_added:
        return False
    expected = _transition(impact.at_bat_index, impact.inning, impact.half == "top",
                           impact.away_after, impact.home_after, impact.away_before, impact.home_before)
    return expected == impact


def _matches(evidence: SelectedAppearance, selector: AppearanceSelector) -> bool:
    if (evidence.game_id, evidence.at_bat_index) != (selector.game_pk, selector.at_bat_index):
        return False
    if evidence.walk_off is not None and not walk_off_matches(evidence, evidence.walk_off):
        return False
    item = evidence.appearance
    if evidence.state != "completed":
        return item is None and evidence.event_type is None and evidence.score_impact is None
    return bool(
        item is not None and item.complete and item.at_bat_index == selector.at_bat_index
        and evidence.inning is not None and evidence.half is not None
        and evidence.event_type in OUTCOMES and item.outcome == OUTCOMES[evidence.event_type]
        and _impact_matches(evidence)
    )


async def answer_appearance_question(service, request, response, start):
    context = request.context
    if context.at_bat_index is None:
        response.status, response.reason = "clarification_required", "missing_appearance_selector"
        response.answer = "Select one plate appearance in this game to describe its recorded outcome."
        return service._finish(response, start)
    selector = AppearanceSelector(game_pk=context.game_pk or context.game_id, at_bat_index=context.at_bat_index)
    name = ToolType.GET_SELECTED_APPEARANCE.value
    started = time.monotonic()
    result, evidence = {}, None
    try:
        raw = await service.tool_registry.execute_tool_cached(name, **selector.model_dump())
        result = raw if isinstance(raw, dict) else {}
        if result.get("success") is True:
            candidate = SelectedAppearance.model_validate(result.get("data"))
            if _matches(candidate, selector):
                evidence = candidate
    except Exception:
        evidence = None
    response.timing.tools_ms = service._elapsed(started)
    response.tools_used.append(ToolCall(
        tool_name=name, input_summary=json.dumps(selector.model_dump(), sort_keys=True),
        success=evidence is not None, cached=bool(result.get("cached")), latency_ms=response.timing.tools_ms,
        error_message=None if evidence is not None else "Selected appearance evidence unavailable",
    ))
    if evidence is None:
        service._abstain(response)
        response.reason = "tool_evidence_missing"
        return service._finish(response, start)
    response.appearance_evidence = evidence
    text = render_selected_appearance(evidence)
    response.answer = text + " [1]"
    response.citations = [Citation(
        source_id=f"tool:{name}:{selector.game_pk}:{selector.at_bat_index}", source_type="tool",
        title="MLB StatsAPI selected plate appearance",
        url=f"https://statsapi.mlb.com/api/v1.1/game/{selector.game_pk}/feed/live",
        section=f"Plate appearance {selector.at_bat_index}", snippet=text[:200],
    )]
    response.status, response.confidence = "answered", "medium"
    if evidence.state != "completed":
        response.status = "partial" if evidence.state == "in_progress" else "insufficient_evidence"
        response.reason, response.confidence = "appearance_evidence_incomplete", "low"
    return service._finish(response, start)