"""
Application configuration via environment variables.

In Python, we use pydantic-settings to handle env vars with type safety
and validation — similar to how you might use zod + dotenv in TypeScript.
BaseSettings automatically reads from .env and validates types.
"""

from functools import lru_cache
from typing import Literal, Optional
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.constants import DEFAULT_ANTHROPIC_MODEL


class Settings(BaseSettings):
    """
    App settings loaded from environment variables.
    
    model_config is Pydantic's way of configuring the model itself —
    similar to Zod's .refine() or schema-level options.
    """
    
    # Database
    database_url: str
    # Neon requires TLS. Only a local throwaway Postgres (localhost) should set this false.
    database_ssl: bool = True
    
    # External APIs
    anthropic_ssl_verify: bool = True
    anthropic_ca_bundle_path: Optional[str] = None
    anthropic_api_key: str | None = None
    mlb_stats_api_base_url: str = "https://statsapi.mlb.com/api/v1"
    mlb_stats_api_live_url: str = "https://ws.statsapi.mlb.com/api/v1.1"
    
    # App settings
    debug: bool = False
    cache_ttl_seconds: int = 300  # 5 minutes default
    # /health/cache is always available locally; on Railway only when enabled.
    cache_stats_enabled: bool = False
    
    # Copilot settings (v1)
    copilot_enabled: bool = True
    copilot_trace_enabled: bool = False
    copilot_max_request_bytes: int = Field(default=16384, gt=0)
    copilot_request_body_timeout_ms: int = Field(default=5000, gt=0)
    copilot_max_concurrent_requests: int = Field(default=4, gt=0)
    copilot_global_requests_per_minute: int = Field(default=120, gt=0)
    copilot_global_requests_per_hour: int = Field(default=1200, gt=0)
    copilot_policy_timeout_ms: int = Field(default=3000, gt=0)
    copilot_policy_max_tokens: int = Field(default=128, gt=0, le=256)
    copilot_max_total_latency_ms: int = Field(default=30000, gt=0)  # 30 second hard timeout
    copilot_max_tokens: int = 2048
    copilot_model: str = DEFAULT_ANTHROPIC_MODEL
    copilot_fallback_model: Optional[str] = None
    copilot_temperature: float = 0.7
    copilot_model_timeout_ms: int = Field(default=12000, gt=0)
    copilot_model_retries: int = 2
    copilot_model_retry_backoff_ms: int = 200
    copilot_tool_retries: int = 2
    copilot_tool_retry_backoff_ms: int = 100
    copilot_mock_llm_enabled: bool = False
    copilot_mock_llm_latency_ms: int = 120

    # RAG settings (Week 3)
    rag_enabled: bool = True
    rag_top_k: int = 4
    rag_min_score: float = 0.18
    rag_chunk_size_chars: int = 700
    rag_max_context_chars: int = Field(default=12000, gt=0)
    # Vector retrieval (pgvector + local embeddings). "lexical" never loads a model
    # or touches pgvector. "shadow" builds the index for /health/retrieval comparisons
    # while the copilot stays lexical. "hybrid" fuses vector ranks into copilot retrieval.
    rag_retrieval_mode: Literal["lexical", "shadow", "hybrid"] = "lexical"
    rag_embedding_model: str = "BAAI/bge-small-en-v1.5"
    rag_embedding_cache_dir: Optional[str] = None
    # /health/retrieval is always available locally; on Railway only when enabled.
    retrieval_debug_enabled: bool = False
    
    # Rate limiting (Milestone 4)
    copilot_rate_limit_enabled: bool = True
    copilot_rate_limit_requests_per_minute: int = 30
    copilot_rate_limit_requests_per_hour: int = 300
    # Legacy setting retained for environment compatibility; body sessions are metadata only.
    copilot_rate_limit_by_session: bool = False
    # Environment (Railway sets this automatically)
    railway_environment: str | None = None
    
    # Cookie/Security settings
    cookie_domain: str | None = None  # e.g., ".mlbsite.com" for production
    frontend_url: str = "http://localhost:5174"  # For CORS
    
    # Web Push (VAPID)
    # Generate a keypair with: vapid --gen  (or see app/services/push_service.py)
    # The public key is shared with the browser; the private key must stay secret.
    vapid_public_key: str | None = None
    vapid_private_key: str | None = None
    # Contact URI for the push service to reach you if there's a problem.
    vapid_subject: str = "mailto:admin@example.com"
    
    # Scoring play watcher
    watcher_enabled: bool = True
    watcher_poll_seconds: int = 10
    # How long before first pitch to start polling. A subscription for a game
    # days away must not hold the serverless database awake until it starts.
    watcher_lead_seconds: int = 600
    
    # Logging. uvicorn configures only its own loggers, leaving the root
    # logger at WARNING - which silently discards every logger.info() in the
    # app, including the watcher's push delivery records.
    log_level: str = "INFO"
    
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        # Ignore env vars this branch doesn't define, so one .env can be shared
        # across branches that add their own settings.
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    """
    Returns a cached singleton of Settings.
    
    @lru_cache is Python's built-in memoization decorator — similar to
    a module-level singleton pattern in JS. The settings are parsed once
    on first call, then returned from cache on subsequent calls.
    """
    return Settings()


def is_production() -> bool:
    """Check if running in production environment."""
    settings = get_settings()
    return settings.railway_environment is not None


def get_cookie_domain() -> str | None:
    """
    Get the cookie domain based on environment.
    
    Returns None for localhost (browser uses current domain),
    or the configured domain for production (e.g., ".mlbsite.com").
    """
    settings = get_settings()
    if settings.railway_environment:
        return settings.cookie_domain
    return None
