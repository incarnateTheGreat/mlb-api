"""Policy-gated orchestration for a single explicit half-inning."""

import json
import time

from app.models.analysis import Citation, ToolCall
from app.models.game_evidence import InningRecap
from app.services.inning_recap import parse_inning_selector, render_inning_recap
from app.services.tools import ToolType


async def answer_inning_question(service, request, response, start):
    game_id = request.context.game_pk or request.context.game_id
    selector = parse_inning_selector(request.query, game_id)
    if selector is None:
        response.status, response.reason = "clarification_required", "missing_inning_selector"
        response.answer = "Which half-inning? Specify one, for example 'bottom of the 9th' or 'top of the seventh'."
        return service._finish(response, start)
    name = ToolType.GET_INNING_RECAP.value
    started = time.monotonic()
    result, recap = {}, None
    try:
        raw = await service.tool_registry.execute_tool_cached(name, **selector.model_dump())
        result = raw if isinstance(raw, dict) else {}
        if result.get("success"):
            candidate = InningRecap.model_validate(result.get("data"))
            if (candidate.game_id, candidate.inning, candidate.half) == (game_id, selector.inning, selector.half):
                recap = candidate
    except Exception:
        recap = None
    response.timing.tools_ms = service._elapsed(started)
    response.tools_used.append(ToolCall(
        tool_name=name, input_summary=json.dumps(selector.model_dump(), sort_keys=True),
        success=recap is not None, cached=bool(result.get("cached")), latency_ms=response.timing.tools_ms,
        error_message=None if recap else "Inning evidence unavailable",
    ))
    if recap is None:
        service._abstain(response)
        response.reason = "tool_evidence_missing"
        return service._finish(response, start)
    response.inning_evidence = recap
    response.answer = render_inning_recap(recap) + " [1]"
    response.citations = [Citation(
        source_id=f"tool:{name}:{game_id}:{selector.inning}:{selector.half}", source_type="tool",
        title="MLB StatsAPI half-inning outcomes",
        url=f"https://statsapi.mlb.com/api/v1.1/game/{game_id}/feed/live",
        section=f"{selector.half.title()} {selector.inning}", snippet=response.answer[:200],
    )]
    response.status, response.confidence = "answered", "medium"
    if not recap.data_complete:
        response.status = "partial" if recap.appearances else "insufficient_evidence"
        response.reason, response.confidence = "inning_evidence_incomplete", "low"
        response.warnings.append("The feed cannot establish a complete half-inning recap")
    else:
        await service._summarize_inning(request, response, start)
    return service._finish(response, start)