"""Bounded baseball-only orchestration with explicit evidence and fallback states."""

import asyncio
import json
import logging
import os
import re
import ssl
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import anthropic
import truststore
from pydantic import BaseModel, ConfigDict, Field

from app.config import get_settings
from app.models.analysis import (
    Citation, CopilotRequest, CopilotResponse, ModelInfo, TimingInfo, ToolCall,
)
from app.models.game_evidence import GameScoringSnapshot
from app.services.copilot_diagnostics import (
    evidence_metadata, exception_metadata, message_metadata, safe_label, text_metadata,
)
from app.services.copilot_policy import (
    POLICY_SYSTEM_PROMPT, SYNTHESIS_SYSTEM_PROMPT, INNING_SYNTHESIS_SYSTEM_PROMPT,
    PolicyDecision, parse_policy_decision,
    normalize_json_envelope,
)
from app.services.game_scoring import render_game_snapshot
from app.services.inning_answers import answer_inning_question
from app.services.appearance_answers import answer_appearance_question
from app.services.player_comparison_answers import answer_player_comparison
from app.services.rag_service import get_rag_service
from app.services.rate_limiter import get_rate_limiter
from app.services.tools import ToolType, get_tool_registry

logger = logging.getLogger(__name__)


class CopilotUnavailable(Exception):
    """A safe, machine-readable failure; never contains provider exception text."""

    def __init__(self, code: str, status_code: int = 503):
        super().__init__(code)
        self.code = code
        self.status_code = status_code


class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=2000)
    evidence_ids: list[str] = Field(min_length=1, max_length=12)


class GroundedAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["answered", "insufficient_evidence"]
    claims: list[Claim] = Field(max_length=12)


@dataclass
class Evidence:
    id: str
    content: str
    citation: Citation


class ExecutionSlots:
    """Process-local, fail-fast concurrency limit; no unbounded waiting queue."""

    def __init__(self):
        self.active = 0

    @contextmanager
    def acquire(self, limit: int):
        # All access occurs on the application's event loop, with no await in this section.
        if self.active >= limit:
            raise CopilotUnavailable("copilot_busy", 429)
        self.active += 1
        try:
            yield
        finally:
            self.active -= 1


_slots = ExecutionSlots()


class CopilotService:
    def __init__(self) -> None:
        self.settings = get_settings()
        self.model = self.settings.copilot_model
        self.model_retries = self.settings.copilot_model_retries
        self.model_retry_backoff_ms = self.settings.copilot_model_retry_backoff_ms
        self.mock_llm_enabled = self.settings.copilot_mock_llm_enabled
        self.mock_llm_latency_ms = self.settings.copilot_mock_llm_latency_ms
        self.tool_registry = get_tool_registry()
        self.rag_service = get_rag_service()
        self.client = None  # Construct only after request/quota checks; close after each query.
        self._owns_client = False
        self._transport = None
        self.rate_limiter = get_rate_limiter()

    async def query(self, request: CopilotRequest, *, identity: str | None = None) -> CopilotResponse:
        """All callers, including scripts and trace, pass the same safety gates."""
        request = CopilotRequest.model_validate(request.model_dump())
        if not self.settings.copilot_enabled:
            raise CopilotUnavailable("copilot_disabled")
        if self.mock_llm_enabled and self.settings.railway_environment is not None:
            raise CopilotUnavailable("mock_mode_not_allowed")
        allowed, _ = self.rate_limiter.is_allowed(identity or "anonymous")
        if not allowed:
            raise CopilotUnavailable("rate_limit_exceeded", 429)
        with _slots.acquire(self.settings.copilot_max_concurrent_requests):
            try:
                async with asyncio.timeout(self.settings.copilot_max_total_latency_ms / 1000):
                    return await self._query(request)
            except TimeoutError:
                raise CopilotUnavailable("request_timeout") from None
            finally:
                await self._close_client()

    async def _close_client(self):
        resource = self.client if self._owns_client else self._transport
        if resource is None:
            return  # Injected clients belong to their caller.
        try:
            # Cleanup has its own small bound, including on request cancellation.
            async with asyncio.timeout(1):
                if self._owns_client:
                    await resource.close()
                else:
                    await resource.aclose()
        except Exception as exc:
            logger.warning("Copilot transport cleanup failed (%s)", type(exc).__name__)
        finally:
            self.client = None
            self._transport = None
            self._owns_client = False

    def _get_client(self):
        if self.client is None:
            if not self.settings.anthropic_api_key:
                raise CopilotUnavailable("provider_unavailable")
            # Do not silently downgrade transport security for the copilot.
            if not self.settings.anthropic_ssl_verify:
                raise CopilotUnavailable("secure_transport_required")
            ca_bundle = self.settings.anthropic_ca_bundle_path or os.environ.get("SSL_CERT_FILE")
            verify = (
                ssl.create_default_context(cafile=str(Path(ca_bundle).expanduser()))
                if ca_bundle else truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            )
            self._transport = anthropic.DefaultAsyncHttpxClient(
                verify=verify, follow_redirects=False,
                timeout=self.settings.copilot_model_timeout_ms / 1000,
            )
            self.client = anthropic.AsyncAnthropic(
                api_key=self.settings.anthropic_api_key,
                http_client=self._transport,
                max_retries=0,  # Avoid multiplicative SDK + application retries.
                timeout=self.settings.copilot_model_timeout_ms / 1000,
            )
            self._owns_client = True
        return self.client

    async def _classify(
        self, request: CopilotRequest, *, request_id: str | None = None,
    ) -> tuple[PolicyDecision, int]:
        start = time.monotonic()
        diagnostics = {
            "event": "copilot_policy_failure",
            "request_id": request_id or str(uuid.uuid4()),
            "model": safe_label(self.model),
            "timeout_ms": self.settings.copilot_policy_timeout_ms,
            "max_tokens": self.settings.copilot_policy_max_tokens,
        }
        stage = "client_initialization"
        try:
            async with asyncio.timeout(self.settings.copilot_policy_timeout_ms / 1000):
                client = self._get_client()
                stage = "request_serialization"
                payload = json.dumps({
                    "query": request.query,
                    "context": request.context.model_dump(exclude_none=True) if request.context else {},
                })
                stage = "provider_request"
                message = await client.messages.create(
                    model=self.model,
                    max_tokens=self.settings.copilot_policy_max_tokens,
                    system=POLICY_SYSTEM_PROMPT,
                    messages=[{"role": "user", "content": payload}],
                )
                stage = "text_extraction"
                diagnostics.update(message_metadata(message))
                text = self._message_text(message)
                diagnostics.update(text_metadata(text))
                stage = "usage_extraction"
                tokens = message.usage.input_tokens + message.usage.output_tokens
                stage = "policy_json_parsing"
                return parse_policy_decision(text), tokens
        except Exception as exc:
            diagnostics.update(exception_metadata(exc))
            diagnostics.update(stage=stage, elapsed_ms=self._elapsed(start))
            if isinstance(exc, CopilotUnavailable) and exc.code in {
                "provider_unavailable", "secure_transport_required",
            }:
                diagnostics["configuration_error"] = exc.code
            # JSON is in the message so plain-text Railway logging retains every field.
            # No traceback, exception message, raw output, query, context, or credentials.
            logger.warning("Copilot policy unavailable (%s) diagnostics=%s",
                           type(exc).__name__, json.dumps(diagnostics, sort_keys=True))
            raise CopilotUnavailable("policy_unavailable") from None

    async def _query(self, request: CopilotRequest) -> CopilotResponse:
        start = time.monotonic()
        mode = self._infer_mode(request.query) if request.mode == "auto" else request.mode
        response = CopilotResponse(
            request_id=str(uuid.uuid4()), answer="", query_mode=mode,
            confidence="low", model_info=ModelInfo(provider="anthropic", model_name=self.model),
            timing=TimingInfo(total_ms=0),
        )
        decision, response.policy_tokens = await self._classify(request, request_id=response.request_id)
        response.timing.orchestration_ms = self._elapsed(start)
        if decision.decision != "allow":
            response.status = "refused" if decision.decision == "refuse" else "clarification_required"
            response.reason = "baseball_only_policy" if decision.decision == "refuse" else "ambiguous_question"
            response.answer = (
                "I can help with public baseball rules, history, statistics, and analysis only."
                if decision.decision == "refuse" else self._clarification_message(request)
            )
            return self._finish(response, start)

        if request.context and request.context.comparison_season is not None:
            return await answer_player_comparison(self, request, response, decision, start)

        # Game-page evidence is deterministic; half-inning prose may be synthesized.
        # Legacy modes remain unchanged unless an explicit appearance is selected.
        if self._uses_game_scoring(request):
            return await self._answer_game_question(request, response, decision, start)

        evidence: list[Evidence] = []
        tool_answer = ""
        if mode in {"tool", "hybrid"}:
            tool_start = time.monotonic()
            tool_answer, tool_evidence = await self._collect_tool(request, response)
            evidence.extend(tool_evidence)
            response.timing.tools_ms = self._elapsed(tool_start)
        if mode == "tool":
            response.answer = tool_answer
            response.citations = [item.citation for item in evidence]
            response.confidence = "high" if evidence else "low"
            return self._finish(response, start)

        self._collect_documents(request, response, evidence)
        return await self._resolve_evidence(request, response, evidence, tool_answer, start)

    @staticmethod
    def _clarification_message(request: CopilotRequest) -> str:
        if request.context and (request.context.game_pk or request.context.game_id):
            return ("For the selected game, ask for the score, scoring progression, one half-inning "
                    "such as 'bottom of the 9th', or the recorded outcome of an explicitly selected plate appearance.")
        return "Please clarify the public baseball question you want answered."

    @staticmethod
    def _uses_game_scoring(request: CopilotRequest) -> bool:
        if request.context and request.context.at_bat_index is not None:
            return True
        return bool(request.mode == "auto" and request.context and (
            request.context.game_pk is not None or request.context.game_id is not None
        ))

    @staticmethod
    def _appearance_question_conflicts(request, intent) -> bool:
        return request.context.at_bat_index is not None and intent not in {"selected_appearance", "unsupported"}

    async def _answer_game_question(self, request, response, decision, start):
        response.query_mode = "tool"
        intent = decision.game_intent
        if self._appearance_question_conflicts(request, intent):
            response.status, response.reason = "clarification_required", "conflicting_appearance_question"
            response.answer = "Ask to describe the selected plate appearance, or clear that selection for another game view."
            return self._finish(response, start)
        if intent is None or intent == "clarify":
            response.status, response.reason = "clarification_required", "ambiguous_game_question"
            response.answer = self._clarification_message(request)
            return self._finish(response, start)
        if intent == "unsupported":
            response.status, response.reason = "insufficient_evidence", "unsupported_game_question"
            response.answer = (
                "This game view supports the score, scoring changes, and recorded outcomes in one half-inning or selected appearance. "
                "It does not explain rules, umpire decisions, player performance causes, or predictions."
            )
            return self._finish(response, start)
        if intent == "inning_summary":
            return await answer_inning_question(self, request, response, start)
        if intent == "selected_appearance":
            return await answer_appearance_question(self, request, response, start)
        game_id = request.context.game_pk or request.context.game_id
        name = ToolType.GET_GAME_SCORING.value
        snapshot = await self._fetch_game_scoring(game_id, response)
        if snapshot is None:
            self._abstain(response)
            response.reason = "tool_evidence_missing"
            return self._finish(response, start)
        response.game_evidence = snapshot
        text, complete = render_game_snapshot(snapshot, intent)
        response.answer = text + " [1]"
        response.citations = [Citation(
            source_id=f"tool:{name}:{game_id}", source_type="tool",
            title="MLB StatsAPI game scoring snapshot",
            url=f"https://statsapi.mlb.com/api/v1.1/game/{game_id}/feed/live",
            snippet=text[:200], section="Completed plate-appearance score transitions",
        )]
        response.status = "answered" if complete else "partial"
        response.confidence = "medium" if complete else "low"
        if not complete:
            response.reason = snapshot.timeline_issue or "score_unavailable"
            response.warnings.append("The requested game view has incomplete scoring evidence")
            if snapshot.away_score is None or snapshot.home_score is None:
                response.status = "insufficient_evidence"
        return self._finish(response, start)

    async def _fetch_game_scoring(self, game_id, response) -> GameScoringSnapshot | None:
        name = ToolType.GET_GAME_SCORING.value
        tool_start = time.monotonic()
        result = {}
        snapshot = None
        try:
            raw_result = await self.tool_registry.execute_tool_cached(name, game_pk=game_id)
            result = raw_result if isinstance(raw_result, dict) else {}
            if result.get("success"):
                snapshot = GameScoringSnapshot.model_validate(result.get("data"))
                if snapshot.game_id != game_id:
                    snapshot = None
        except Exception as exc:
            logger.warning("Game scoring lookup failed (%s)", type(exc).__name__)
        response.timing.tools_ms = self._elapsed(tool_start)
        response.tools_used.append(ToolCall(
            tool_name=name, input_summary=json.dumps({"game_pk": game_id}),
            success=snapshot is not None, latency_ms=response.timing.tools_ms,
            cached=bool(result.get("cached")),
            error_message=None if snapshot is not None else "Game scoring evidence unavailable",
        ))
        return snapshot

    def _collect_documents(self, request, response, evidence):
        retrieval_start = time.monotonic()
        if self.settings.rag_enabled:
            try:
                results = self.rag_service.retrieve(request.query, top_k=self.settings.rag_top_k)
                remaining = self.settings.rag_max_context_chars
                for item in results:
                    passage = item.text or item.snippet
                    # Preserve whole passages instead of silently truncating supporting conditions.
                    if not passage.strip() or len(passage) > remaining:
                        continue
                    remaining -= len(passage)
                    evidence.append(Evidence(
                        id=f"D{len(evidence) + 1}", content=passage,
                        citation=Citation(source_id=item.source_id, source_type="document",
                                          title=item.title, url=item.url, snippet=item.snippet,
                                          section=item.section),
                    ))
            except Exception as exc:
                logger.warning("Copilot retrieval failed (%s)", type(exc).__name__)
                response.warnings.append("Document retrieval unavailable")
        response.timing.retrieval_ms = self._elapsed(retrieval_start)

    async def _resolve_evidence(self, request, response, evidence, tool_answer, start):
        mode = response.query_mode
        documents = [item for item in evidence if item.citation.source_type == "document"]
        tool_ok = any(tool.success for tool in response.tools_used)
        if not documents:
            response.warnings.append("No relevant RAG chunks retrieved; confidence reduced")
        if not evidence:
            self._abstain(response)
            return self._finish(response, start)
        if mode == "hybrid" and not documents:
            # No reason to ask an LLM to embellish the only supported tool facts.
            response.answer = tool_answer
            response.citations = [item.citation for item in evidence]
            response.status, response.reason = "partial", "document_evidence_missing"
            response.confidence = "medium"
            return self._finish(response, start)

        model_start = time.monotonic()
        answer = await self._synthesize(request, evidence, tool_ok, response)
        response.timing.model_ms = self._elapsed(model_start)
        if answer is None:
            # Explicit fallback branch: never attach document citations to a tool-only answer.
            if tool_ok:
                response.answer = tool_answer
                response.status, response.reason = "partial", "synthesis_unavailable"
                response.confidence = "medium"
                response.citations = [e.citation for e in evidence if e.citation.source_type == "tool"]
            else:
                self._abstain(response)
            return self._finish(response, start)
        if answer.status == "insufficient_evidence":
            self._abstain(response)
            return self._finish(response, start)

        self._render_answer(answer, evidence, response, tool_ok)
        return self._finish(response, start)

    @staticmethod
    def _render_answer(answer, evidence, response, tool_ok):
        lookup = {item.id: item for item in evidence}
        used_ids = list(dict.fromkeys(eid for claim in answer.claims for eid in claim.evidence_ids))
        response.citations = [lookup[eid].citation for eid in used_ids]
        labels = {eid: index for index, eid in enumerate(used_ids, start=1)}
        response.answer = "\n\n".join(
            f"{claim.text} " + " ".join(f"[{labels[eid]}]" for eid in dict.fromkeys(claim.evidence_ids))
            for claim in answer.claims
        )
        # These are evidence-sufficiency labels, not probabilities or semantic verification.
        response.confidence = "medium"
        response.status, response.reason = "answered", None
        cited_tool = any(item.source_type == "tool" for item in response.citations)
        cited_doc = any(item.source_type == "document" for item in response.citations)
        if response.query_mode == "hybrid" and not (tool_ok and cited_tool and cited_doc):
            response.status, response.reason = "partial", "incomplete_hybrid_evidence"
            response.confidence = "low"

    async def _collect_tool(self, request, response) -> tuple[str, list[Evidence]]:
        selected = self._select_tool(request)
        if selected is None:
            response.status, response.reason = "clarification_required", "missing_tool_context"
            response.warnings.append("No matching deterministic tool found for query/context")
            return ("Provide a game ID, team ID with start/end dates, or player ID with season.", [])
        name, inputs = selected
        start = time.monotonic()
        try:
            result = await self.tool_registry.execute_tool_cached(name, **inputs)
        except Exception as exc:
            logger.warning("Copilot tool failed (%s)", type(exc).__name__)
            result = {"success": False}
        data = result.get("data", {})
        tool_answer = self._format_tool_answer(name, data) if result.get("success") else None
        success = tool_answer is not None
        response.tools_used.append(ToolCall(
            tool_name=name, input_summary=json.dumps(inputs, sort_keys=True), success=success,
            latency_ms=self._elapsed(start), cached=bool(result.get("cached")),
            error_message=None if success else "MLB data unavailable or incomplete",
        ))
        if not success:
            response.status, response.reason = "insufficient_evidence", "tool_evidence_missing"
            response.warnings.append("MLB lookup failed or returned incomplete evidence")
            return ("I do not have sufficient MLB data to answer this lookup.", [])
        citation = Citation(source_id=f"tool:{name}", source_type="tool",
                            title=f"MLB StatsAPI via {name}", url="https://statsapi.mlb.com/",
                            snippet=tool_answer[:200])
        # A bounded, deterministic fact summary avoids passing arbitrary API fields as instructions.
        return tool_answer, [Evidence(id="T1", content=tool_answer, citation=citation)]

    async def _summarize_inning(self, request, response, start):
        """Optional narrative over bounded evidence; preserve facts on any failure."""
        recap = response.inning_evidence
        if not recap.data_complete or recap.truncated or not recap.appearances or recap.state not in {"completed", "in_progress"}:
            return
        # Exclude irrelevant numeric IDs/timestamps from the literal-validation pool.
        content = recap.model_dump(include={"inning", "half", "state", "totals", "appearances"})
        for appearance in content["appearances"]:
            appearance.pop("at_bat_index")
        evidence = [Evidence("T1", json.dumps(content), response.citations[0])]
        # Policy already selected the operation; do not forward arbitrary user instructions.
        summary_request = request.model_copy(update={
            "query": f"Recap the {recap.half} of inning {recap.inning} from the supplied snapshot.",
        })
        remaining = self.settings.copilot_max_total_latency_ms / 1000 - (time.monotonic() - start) - 0.05
        model_start = time.monotonic()
        answer = None
        try:
            if remaining > 0:
                async with asyncio.timeout(remaining):
                    answer = await self._synthesize(
                        summary_request, evidence, True, response,
                        system_prompt=INNING_SYNTHESIS_SYSTEM_PROMPT,
                    )
        except TimeoutError:
            response.warnings.append("Inning narrative exceeded the remaining time budget")
        finally:
            response.timing.model_ms = self._elapsed(model_start)
            response.timing.synthesis_ms = response.timing.model_ms
        if answer is not None and answer.status == "answered":
            self._render_answer(answer, evidence, response, True)
        else:
            response.status, response.reason = "partial", "synthesis_unavailable"
            response.warnings.append("Narrative unavailable; showing recorded half-inning outcomes instead")

    async def _synthesize(self, request, evidence, tool_ok, response, *, system_prompt=SYNTHESIS_SYSTEM_PROMPT) -> GroundedAnswer | None:
        if self.mock_llm_enabled:
            await asyncio.sleep(self.mock_llm_latency_ms / 1000)
            response.warnings.append("Mock LLM mode enabled; synthesis output is simulated")
            response.model_info = ModelInfo(model_name=f"{self.model} (mock)")
            return GroundedAnswer(status="answered", claims=[Claim(
                text="Mock synthesis: evidence was retrieved; no factual answer was generated.",
                evidence_ids=[item.id for item in evidence],
            )])
        start = time.monotonic()
        diagnostics = {
            "event": "copilot_synthesis_failure", "request_id": response.request_id,
            "model": safe_label(self.model), "stage": "request_serialization",
            "timeout_ms": self.settings.copilot_model_timeout_ms,
            "max_tokens": min(request.max_tokens, self.settings.copilot_max_tokens),
            **evidence_metadata(evidence),
        }
        try:
            payload = json.dumps({
                "question": request.query,
                "tool_data_available": tool_ok,
                "evidence": [{"id": e.id, "type": e.citation.source_type, "content": e.content}
                             for e in evidence],
            })
            async with asyncio.timeout(self.settings.copilot_model_timeout_ms / 1000):
                text = await self._generate(payload, request.max_tokens, response, diagnostics=diagnostics,
                                            system_prompt=system_prompt)
            diagnostics.update(text_metadata(text))
            diagnostics["stage"] = "synthesis_json_validation"
            normalized = normalize_json_envelope(text)
            diagnostics["json_envelope_unwrapped"] = normalized != text.strip()
            answer = GroundedAnswer.model_validate_json(normalized)
            diagnostics.update(stage="status_validation", claim_count=len(answer.claims))
            valid_ids = {e.id for e in evidence}
            if answer.status == "answered" and not answer.claims:
                diagnostics["rejection_reason"] = "missing_claims"
                raise ValueError("Missing claims")
            if answer.status == "insufficient_evidence" and answer.claims:
                diagnostics["rejection_reason"] = "contradictory_status"
                raise ValueError("Contradictory status")
            diagnostics["stage"] = "citation_validation"
            if any(eid not in valid_ids for claim in answer.claims for eid in claim.evidence_ids):
                diagnostics["rejection_reason"] = "unknown_citation"
                raise ValueError("Unknown citation")
            diagnostics["stage"] = "claim_validation"
            self._check_claims(answer, evidence, diagnostics=diagnostics)
            return answer
        except Exception as exc:
            diagnostics.update(exception_metadata(exc))
            diagnostics["elapsed_ms"] = self._elapsed(start)
            logger.warning("Copilot synthesis rejected (%s) diagnostics=%s",
                           type(exc).__name__, json.dumps(diagnostics, sort_keys=True))
            response.warnings.append("Synthesis unavailable or invalid evidence references")
            return None

    @staticmethod
    def _check_claims(answer: GroundedAnswer, evidence: list[Evidence], *, diagnostics=None) -> None:
        """Necessary checks, not a proof of entailment or protection against all injections."""
        diagnostics = diagnostics if diagnostics is not None else {}
        lookup = {e.id: e.content for e in evidence}
        for index, claim in enumerate(answer.claims):
            diagnostics["claim_index"] = index
            if not claim.text.strip() or re.search(r"https?://|<[^>]+>", claim.text, re.IGNORECASE):
                diagnostics["rejection_reason"] = "non_plain_text_claim"
                raise ValueError("Claims must be plain text without links or markup")
            cited_text = " ".join(lookup[eid] for eid in claim.evidence_ids)
            # Prevent novel numeric literals. This does NOT verify which statistic a number describes.
            numeric_literals = r"(?<!\w)(?:\d+(?:\.\d+)?|\.\d+)(?!\w)"
            available_numbers = set(re.findall(numeric_literals, cited_text))
            if not set(re.findall(numeric_literals, claim.text)).issubset(available_numbers):
                diagnostics["rejection_reason"] = "unsupported_numeric_literal"
                raise ValueError("Unsupported numeric literal")

    async def _generate(self, payload, max_tokens, response, *, diagnostics=None, system_prompt=SYNTHESIS_SYSTEM_PROMPT) -> str:
        diagnostics = diagnostics if diagnostics is not None else {}
        models = list(dict.fromkeys(filter(None, [self.model, self.settings.copilot_fallback_model])))
        for model in models:
            for attempt in range(max(1, self.model_retries + 1)):
                diagnostics.update(model=safe_label(model), attempt=attempt + 1, stage="client_initialization")
                try:
                    client = self._get_client()
                    diagnostics["stage"] = "provider_request"
                    message = await client.messages.create(
                        model=model, max_tokens=min(max_tokens, self.settings.copilot_max_tokens),
                        system=system_prompt,
                        messages=[{"role": "user", "content": payload}],
                    )
                    diagnostics["stage"] = "response_metadata"
                    diagnostics.update(message_metadata(message))
                    diagnostics["stage"] = "usage_extraction"
                    response.model_info = ModelInfo(
                        model_name=model, prompt_tokens=message.usage.input_tokens,
                        completion_tokens=message.usage.output_tokens,
                        total_tokens=message.usage.input_tokens + message.usage.output_tokens,
                    )
                    diagnostics["stage"] = "text_extraction"
                    return self._message_text(message)
                except (anthropic.APIConnectionError, anthropic.RateLimitError,
                        anthropic.InternalServerError) as exc:
                    diagnostics["last_provider_error"] = exception_metadata(exc)
                    if attempt < self.model_retries:
                        diagnostics["stage"] = "retry_backoff"
                        await asyncio.sleep(min(5, self.model_retry_backoff_ms / 1000 * 2 ** attempt))
        diagnostics["stage"] = "provider_exhausted"
        raise CopilotUnavailable("provider_unavailable")

    @staticmethod
    def _message_text(message) -> str:
        if getattr(message, "stop_reason", None) == "max_tokens":
            raise ValueError("Truncated provider output")
        return "\n".join(block.text for block in message.content if getattr(block, "text", None))

    @staticmethod
    def _abstain(response):
        response.answer = "I do not have enough supporting evidence to answer reliably."
        response.status, response.reason = "insufficient_evidence", "insufficient_evidence"
        response.confidence, response.citations = "low", []

    @staticmethod
    def _elapsed(start):
        return int((time.monotonic() - start) * 1000)

    def _finish(self, response, start):
        response.timing.total_ms = self._elapsed(start)
        return response

    def _infer_mode(self, query: str) -> str:
        lowered = query.lower()
        tool = any(word in lowered for word in ("live", "score", "stats", "game", "player", "today"))
        rag = any(word in lowered for word in ("rule", "history", "explain", "how", "why", "definition"))
        if tool and rag:
            return "hybrid"
        return "rag" if rag else "tool"

    def _select_tool(self, request: CopilotRequest) -> tuple[str, dict[str, Any]] | None:
        ctx = request.context
        if ctx is None:
            return None
        if ctx.game_pk is not None or ctx.game_id is not None:
            return ToolType.GET_GAME_SUMMARY.value, {"game_pk": ctx.game_pk or ctx.game_id}
        if ctx.team_id is not None and ctx.start_date and ctx.end_date:
            return ToolType.GET_TEAM_SCHEDULE.value, {
                "team_id": ctx.team_id, "start_date": ctx.start_date, "end_date": ctx.end_date,
            }
        if ctx.player_id is not None and ctx.season is not None:
            return ToolType.GET_PLAYER_STAT_SPLIT.value, {
                "player_id": ctx.player_id, "season": ctx.season, "split_type": ctx.split_type or "season",
            }
        return None

    def _format_tool_answer(self, name: str, data: dict) -> str | None:
        if not isinstance(data, dict):
            return None
        if name == ToolType.GET_GAME_SUMMARY.value:
            home, away = data.get("home_team") or {}, data.get("away_team") or {}
            if not all(team.get("name") and team.get("runs") is not None for team in (home, away)):
                return None
            return (f"{away['name']} {away['runs']} - {home['name']} {home['runs']}. "
                    f"Status: {(data.get('status') or {}).get('detailed_state', 'Unknown')}.")
        if name == ToolType.GET_TEAM_SCHEDULE.value:
            if data.get("games_count") is None:
                return None
            return (f"Found {data['games_count']} games for team {data.get('team_id')} "
                    f"between {data.get('start_date')} and {data.get('end_date')}.")
        stats = data.get("stats") or {}
        if not isinstance(stats, dict):
            return None
        group = data.get("stats_group", "hitting")
        fields = {"ERA": "era", "SO": "strikeOuts", "IP": "inningsPitched"} if group == "pitching" else {
            "HR": "homeRuns", "AVG": "avg", "RBI": "rbi",
        }
        values = [f"{label}={stats[key]}" for label, key in fields.items() if stats.get(key) is not None]
        if not values:
            return None
        return (f"Player {data.get('player_id')} {data.get('season')} {group} stats include "
                + ", ".join(values) + ".")


def get_copilot_service() -> CopilotService:
    return CopilotService()