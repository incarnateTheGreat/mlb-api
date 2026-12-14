"""
FastAPI application entry point.

FastAPI is similar to Express but with built-in OpenAPI docs,
request validation via Pydantic, and native async support.
Run with: uvicorn app.main:app --reload
"""

from contextlib import asynccontextmanager, suppress
from typing import AsyncGenerator

import asyncio
import logging
import sys

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import get_settings, is_production
from app.database import init_db, close_db
from app.middleware import CSRFMiddleware
from app.middleware.ai_request_limits import AIRequestLimitsMiddleware
from app.routers import (
    auth,
    games,
    players,
    matchups,
    analysis,
    notifications,
    postseason,
    preview,
    search,
    standings,
    teams,
)
from app.services import db_metrics, push_service
from app.services.memory_cache import get_cache_stats
from app.services.rag_service import get_rag_service
from app.services.scoring_watcher import run_scoring_watcher
from app.services.vector_index import start_vector_index

logger = logging.getLogger(__name__)


def _configure_logging() -> None:
    """Make the app's own log records visible.

    uvicorn configures only the "uvicorn*" loggers and leaves the root logger
    alone, so records from `app.*` fall through to `logging.lastResort`, which
    drops anything below WARNING. Every logger.info() in the app - including
    the scoring watcher's record of which pushes were delivered - was being
    discarded in production, which is what made a missed notification
    impossible to diagnose after the fact.

    Deliberately scoped to the `app` namespace rather than the root logger:
    SQLAlchemy attaches its own handler when `echo` is on, so configuring the
    root would print every statement twice.

    Records are split across stdout and stderr by level because Railway
    derives a log's severity from the stream it arrived on. Sending INFO to
    stderr tagged routine delivery records as "error", which is exactly what
    makes the undelivered-play ERROR impossible to pick out of the noise.
    """
    settings = get_settings()
    level = getattr(logging, settings.log_level.upper(), logging.INFO)

    app_logger = logging.getLogger("app")

    # Re-entering the lifespan must not stack handlers and duplicate output.
    if not app_logger.handlers:
        formatter = logging.Formatter(
            "%(asctime)s %(levelname)s %(name)s: %(message)s"
        )

        routine = logging.StreamHandler(sys.stdout)
        routine.setFormatter(formatter)
        routine.addFilter(lambda record: record.levelno < logging.WARNING)

        problems = logging.StreamHandler(sys.stderr)
        problems.setFormatter(formatter)
        problems.setLevel(logging.WARNING)

        app_logger.addHandler(routine)
        app_logger.addHandler(problems)

    app_logger.setLevel(level)

    # The handlers above are the ones that emit; propagating as well would
    # duplicate records through any root handler.
    app_logger.propagate = False


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """
    Lifespan context manager for startup/shutdown events.
    
    This is FastAPI's way of handling app lifecycle —
    similar to Next.js instrumentation or Remix's entry.server.tsx.
    Code before `yield` runs on startup, code after runs on shutdown.
    """
    # Startup
    _configure_logging()

    await init_db()

    # The scoring play watcher polls MLB on the server's own schedule so push
    # notifications can fire while every subscriber's browser is closed.
    watcher_task: asyncio.Task | None = None
    settings = get_settings()

    if settings.watcher_enabled and push_service.is_push_configured():
        watcher_task = asyncio.create_task(run_scoring_watcher())
    elif settings.watcher_enabled:
        logger.warning(
            "Scoring watcher disabled: VAPID keys are not configured."
        )

    # Builds in the background so a model download never delays startup.
    vector_task = start_vector_index(settings, get_rag_service())

    yield

    # Shutdown
    for task in (watcher_task, vector_task):
        if task is None:
            continue
        task.cancel()

        # The watcher re-raises CancelledError to stop; that's expected here.
        with suppress(asyncio.CancelledError):
            await task

    await close_db()


app = FastAPI(
    title="MLB API",
    description="FastAPI backend for MLB stats and AI-powered analysis",
    version="1.0.0",
    lifespan=lifespan,
)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    # Pydantic's default error details include the offending input (possibly credentials).
    if request.url.path.startswith("/analysis/"):
        return JSONResponse(status_code=422, content={"detail": {"code": "invalid_ai_request"}})
    return await request_validation_exception_handler(request, exc)

# CORS configuration — allow your React Router frontend.
# Credentials are sent cross-origin, so the origin list must stay an explicit
# allowlist: "*" is invalid with allow_credentials=True and would be a hole.
# The localhost entries exist for local development only and are dropped in
# production, where a malicious app bound to a dev port could otherwise call
# this API with the user's cookies attached.
_cors_origins = [get_settings().frontend_url]
if not is_production():
    _cors_origins += [
        "http://localhost:3000",
        "http://localhost:5173",  # Vite dev server (default)
        "http://localhost:5174",  # Vite dev server (alternate)
    ]

app.add_middleware(
    CORSMiddleware,
    allow_origins=sorted(set(_cors_origins)),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# CSRF protection middleware
# Validates X-CSRF-Token header matches csrf_token cookie on mutative requests
app.add_middleware(CSRFMiddleware)

# Starlette's last registered middleware runs first, before CSRF reads the body.
app.add_middleware(AIRequestLimitsMiddleware)

# Register routers (like Express Router or Remix route modules)
app.include_router(auth.router)  # No prefix, routes are /auth/*
app.include_router(games.router, prefix="/games", tags=["games"])
app.include_router(players.router, prefix="/players", tags=["players"])
app.include_router(matchups.router, prefix="/matchups", tags=["matchups"])
app.include_router(preview.router, prefix="/games", tags=["preview"])
app.include_router(analysis.router, prefix="/analysis", tags=["analysis"])
app.include_router(standings.router, prefix="/standings", tags=["standings"])
app.include_router(postseason.router, prefix="/postseason", tags=["postseason"])
app.include_router(teams.router, prefix="/teams", tags=["teams"])
app.include_router(search.router, prefix="/search", tags=["search"])
app.include_router(notifications.router)  # Routes are /notifications/*


@app.get("/health")
async def health_check():
    """Health check endpoint for load balancers and monitoring."""
    # Database usage rides along because there is nowhere else to read it:
    # Neon's consumption API is paid-plan only, and the Console keeps a single
    # day of history on Free. Aggregate counters only - no query text, no row
    # data, nothing tied to a user.
    usage = db_metrics.snapshot()

    return {
        "status": "healthy",
        "debug": get_settings().debug,
        "database": {
            "queries": usage.queries,
            "connections": usage.connections,
            "awakeHours": round(usage.awake_hours, 3),
            "uptimeHours": round(usage.uptime_seconds / 3600, 3),
            "awakePercent": round(usage.awake_fraction * 100, 1),
            "estimatedCuHours": round(usage.cu_hours, 3),
        },
    }


@app.get("/health/cache", responses={404: {"description": "Cache stats disabled"}})
async def cache_health():
    """Per-cache size, limits, and hit/miss counters since startup.

    Counts only: no cache keys or cached data. Always available locally; on
    Railway only when CACHE_STATS_ENABLED is set.
    """
    settings = get_settings()
    if settings.railway_environment is not None and not settings.cache_stats_enabled:
        raise HTTPException(status_code=404, detail={"code": "cache_stats_disabled"})
    return {"caches": get_cache_stats()}


def _ranking(hits) -> list[dict] | None:
    if hits is None:
        return None
    return [
        {"rank": rank, "chunk_id": hit.chunk_id, "source_id": hit.source_id,
         "section": hit.section, "url": hit.url, "score": round(hit.score, 4), "text": hit.text}
        for rank, hit in enumerate(hits, 1)
    ]


@app.get("/health/retrieval", responses={404: {"description": "Retrieval debug disabled"}})
async def retrieval_health(
    q: str | None = Query(default=None, min_length=1, max_length=300,
                          description="Optional question to rank with every method"),
):
    """Retrieval mode and vector index state; with `q`, each method's top passages.

    Returns public corpus passages only. Always available locally; on Railway
    only when RETRIEVAL_DEBUG_ENABLED is set.
    """
    settings = get_settings()
    if settings.railway_environment is not None and not settings.retrieval_debug_enabled:
        raise HTTPException(status_code=404, detail={"code": "retrieval_debug_disabled"})
    rag = get_rag_service()
    rag.ensure_ingested()
    index = rag.vector_index
    body: dict = {
        "mode": settings.rag_retrieval_mode,
        "corpus_passages": len(rag._chunks),
        "index": index.status() if index is not None else {"state": "disabled"},
    }
    if q is not None:
        try:
            rankings = await rag.compare(q)
        except Exception as exc:
            logger.warning("Retrieval comparison failed (%s)", type(exc).__name__)
            raise HTTPException(status_code=503, detail={"code": "retrieval_comparison_failed"})
        body["query"] = q
        body["rankings"] = {method: _ranking(hits) for method, hits in rankings.items()}
    return body


@app.get("/")
async def root():
    """Root endpoint with API info."""
    return {
        "name": "MLB API",
        "version": "1.0.0",
        "docs": "/docs",
        "health": "/health",
    }
