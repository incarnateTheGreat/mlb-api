"""Extractive Hybrid composition: calculated facts plus a retrieved OPS passage.

The classifier selects only a bounded intent. No model writes numerical claims,
associates values with seasons, or supplies causation in this first slice.
"""

import json
import re
import time

from app.models.analysis import Citation, ToolCall
from app.models.player_comparison import PlayerComparison
from app.services.player_comparison import (
    COUNT_FIELDS, OPS_QUERY, OPS_SECTION, RATE_FIELDS, compare_seasons,
    render_comparison, render_ops_changes,
)
from app.services.tools import ToolType


def _has_values(season) -> bool:
    return any(getattr(season, name) is not None for name in (*RATE_FIELDS, *COUNT_FIELDS))


async def _fetch(service, request, response) -> PlayerComparison | None:
    ctx = request.context
    inputs = {"player_id": ctx.player_id, "season": ctx.season, "comparison_season": ctx.comparison_season}
    started = time.monotonic()
    result, evidence = {}, None
    try:
        raw = await service.tool_registry.execute_tool_cached(ToolType.COMPARE_HITTING_SEASONS.value, **inputs)
        result = raw if isinstance(raw, dict) else {}
        if result.get("success"):
            parsed = PlayerComparison.model_validate(result.get("data"))
            if (parsed.player_id, parsed.baseline.player_id, parsed.comparison.player_id,
                parsed.baseline.season, parsed.comparison.season) == (
                ctx.player_id, ctx.player_id, ctx.player_id, ctx.season, ctx.comparison_season,
            ):
                # Recalculate differences; never trust a supplied/cached delta field.
                evidence = compare_seasons(parsed.baseline, parsed.comparison)
    except Exception:
        evidence = None  # Provider bodies/credentials are not logged or returned.
    response.timing.tools_ms = service._elapsed(started)
    response.tools_used.append(ToolCall(
        tool_name=ToolType.COMPARE_HITTING_SEASONS.value, input_summary=json.dumps(inputs, sort_keys=True),
        success=evidence is not None, latency_ms=response.timing.tools_ms, cached=bool(result.get("cached")),
        error_message=None if evidence is not None else "Player comparison evidence unavailable",
    ))
    return evidence


def _citations(evidence: PlayerComparison) -> list[Citation]:
    return [Citation(
        source_id=f"tool:hitting:{season.player_id}:{season.season}", source_type="tool",
        title=f"MLB regular-season hitting: player {season.player_id}, {season.season}",
        url=f"https://statsapi.mlb.com/api/v1/people/{season.player_id}/stats"
            f"?stats=season&group=hitting&gameType=R&sportIds=1&season={season.season}",
        snippet=f"Player {season.player_id}, {season.season}: AVG={season.avg}, OBP={season.obp}, "
                f"SLG={season.slg}, OPS={season.ops}; retrieved {season.fetched_at.isoformat()}",
    ) for season in (evidence.baseline, evidence.comparison) if _has_values(season)]


async def _ops_document(service):
    if not service.settings.rag_enabled:
        return None
    try:
        hits = await service.rag_service.search(OPS_QUERY, top_k=service.settings.rag_top_k)
        for hit in hits:
            if (hit.source_id == "stats_sabermetrics" and hit.section.split(" > ")[-1] == OPS_SECTION
                    and hit.url == "https://www.mlb.com/glossary/standard-stats/on-base-plus-slugging"
                    and hit.text and len(hit.text) <= service.settings.rag_max_context_chars
                    and not re.search(r"https?://|<[^>]+>", hit.text, re.IGNORECASE)):
                return hit
    except Exception:
        return None
    return None


async def answer_player_comparison(service, request, response, decision, start):
    intent = decision.player_intent
    response.query_mode = "hybrid" if intent == "ops_change" and request.mode != "tool" else "tool"
    if intent not in {"compare", "ops_change"}:
        response.status = "insufficient_evidence" if intent == "unsupported" else "clarification_required"
        response.reason = "unsupported_player_comparison" if intent == "unsupported" else "ambiguous_player_comparison"
        response.answer = ("Ask about changes in this hitter's selected regular seasons or how OBP and SLG "
                           "relate to OPS. Rankings, predictions, injuries, and other causes are not supported.")
        return service._finish(response, start)
    evidence = await _fetch(service, request, response)
    if evidence is None:
        service._abstain(response)
        response.reason = "tool_evidence_missing"
        return service._finish(response, start)
    response.player_comparison = evidence
    response.citations = _citations(evidence)
    if not response.citations:
        service._abstain(response)
        response.reason = "player_statistics_missing"
        return service._finish(response, start)
    labels = " ".join(f"[{index}]" for index in range(1, len(response.citations) + 1))
    response.answer = render_comparison(evidence) + " " + labels
    response.status = "answered" if evidence.complete else "partial"
    response.confidence = "medium" if evidence.complete else "low"
    if not evidence.complete:
        response.reason = "player_statistics_incomplete"
        response.warnings.append("Missing, invalid, or ambiguous season values were not filled in")
    if intent == "ops_change":
        await _append_ops(service, request, response, evidence, labels)
    return service._finish(response, start)


async def _append_ops(service, request, response, evidence, labels):
    if request.mode == "tool":
        response.status, response.reason = "partial", "explanation_requires_hybrid"
        response.warnings.append("Tool-only mode returns statistics, not the requested corpus explanation")
        return
    started = time.monotonic()
    document = await _ops_document(service)
    response.timing.retrieval_ms = service._elapsed(started)
    math = render_ops_changes(evidence)
    if document is None:
        response.status, response.reason = "partial", response.reason or "document_evidence_missing"
        response.warnings.append("The OPS explanation passage was not available; only statistics are shown")
        return
    if math is not None:
        response.answer += "\n\n" + math + " " + labels
    else:
        response.status, response.reason = "partial", "player_statistics_incomplete"
        response.answer += "\n\nThe selected seasons lack rates needed to explain the OPS change."
    response.citations.append(Citation(source_id=document.source_id, source_type="document",
                                       title=document.title, url=document.url,
                                       section=document.section, snippet=document.snippet,
                                       chunk_id=document.chunk_id,
                                       retrieval_method=document.method))
    # Preserve the complete local paragraph, including its explicit hypothetical-example
    # caveat. Never substitute its example numbers for the player's missing statistics.
    body = "\n".join(line for line in document.text.splitlines() if not line.startswith("#")).strip()
    response.answer += ("\n\nGeneral OPS reference (any worked-example numbers below are NOT this player's stats):\n"
                        + body + f" [{len(response.citations)}]")