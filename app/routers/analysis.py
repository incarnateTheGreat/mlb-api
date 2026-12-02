"""AI endpoints: one guarded execution path, no unrestricted custom-generation bypass."""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request

from app.config import get_settings
from app.models.analysis import CopilotRequest, CopilotResponse
from app.models.trace import CopilotTrace, TraceStep
from app.services.copilot_service import CopilotService, CopilotUnavailable, get_copilot_service

logger = logging.getLogger(__name__)
router = APIRouter()


async def _execute(request: CopilotRequest, http_request: Request, service: CopilotService):
    # Never use body session IDs, cookies, or directly parse X-Forwarded-For.
    # Configure the ASGI server to trust only the actual ingress proxy addresses.
    identity = http_request.client.host if http_request.client else "anonymous"
    try:
        return await service.query(request, identity=identity)
    except CopilotUnavailable as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code}) from None
    except Exception as exc:
        # Deliberately omit traceback/message: provider exceptions can include sensitive bodies.
        logger.warning("Copilot request failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail={"code": "copilot_unavailable"}) from None


@router.post(
    "/copilot/query",
    responses={
        413: {"description": "Request body too large"},
        429: {"description": "Request or concurrency quota exceeded"},
        503: {"description": "Policy, provider, or execution unavailable"},
    },
)
async def copilot_query(
    request: CopilotRequest,
    http_request: Request,
    copilot_service: Annotated[CopilotService, Depends(get_copilot_service)],
) -> CopilotResponse:
    """Baseball-only tool/RAG/hybrid query. Refusals and abstentions have explicit status.

    Policy classification precedes data access in every mode, including tool-only.
    `session_id` is metadata, not an authentication or rate-limit identity.
    `policy_tokens` are separate from synthesis token usage in `model_info`.
    Citation IDs are validated; their presence is not proof of semantic correctness.
    """
    return await _execute(request, http_request, copilot_service)


@router.post("/custom", responses={410: {"description": "Unrestricted analysis retired"}})
async def generate_custom_analysis():
    """Disabled until custom context can meet the same policy/evidence guarantees."""
    raise HTTPException(status_code=410, detail={"code": "use_copilot_query"})


@router.post(
    "/copilot/trace",
    responses={
        404: {"description": "Trace disabled"},
        429: {"description": "Request or concurrency quota exceeded"},
        503: {"description": "Copilot unavailable"},
    },
)
async def copilot_trace(
    request: CopilotRequest,
    http_request: Request,
    copilot_service: Annotated[CopilotService, Depends(get_copilot_service)],
) -> CopilotTrace:
    """Local opt-in trace of one guarded execution, never a second unguarded retrieval.

    Production traces remain disabled until developer authorization is implemented.
    Only measured stages and returned evidence are shown; no reconstructed prompts.
    """
    settings = get_settings()
    if settings.railway_environment is not None or not settings.copilot_trace_enabled:
        raise HTTPException(status_code=404, detail={"code": "trace_disabled"})
    response = await _execute(request, http_request, copilot_service)
    return CopilotTrace(
        request_id=response.request_id, query=request.query, mode=response.query_mode,
        total_ms=response.timing.total_ms,
        steps=[
            TraceStep(step_number=1, stage_name="Policy and routing",
                      description="Classified request before evidence access",
                      timing_ms=response.timing.orchestration_ms,
                      details={"status": response.status, "reason": response.reason,
                               "policy_tokens": response.policy_tokens}),
            TraceStep(step_number=2, stage_name="Tools", description="Read-only MLB data lookups",
                      timing_ms=response.timing.tools_ms,
                      details={"tools": [tool.model_dump() for tool in response.tools_used]}),
            TraceStep(step_number=3, stage_name="Retrieval", description="Document evidence retrieval",
                      timing_ms=response.timing.retrieval_ms),
            TraceStep(step_number=4, stage_name="Synthesis", description="Synthesis and output validation",
                      timing_ms=response.timing.model_ms,
                      details={"model_info": response.model_info.model_dump()}),
        ],
        final_response=response.model_dump(mode="json"),
    )


@router.get("/health")
async def analysis_health():
    """Configuration only, not a live provider check."""
    settings = get_settings()
    return {
        "status": "configured" if settings.anthropic_api_key and settings.copilot_enabled else "unavailable",
        "model": settings.copilot_model,
    }