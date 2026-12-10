"""
Pydantic models for AI-generated analysis responses.
"""

from datetime import date, datetime
from typing import Literal, Optional, Self
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.constants import DEFAULT_ANTHROPIC_MODEL
from app.models.game_evidence import GameScoringSnapshot, InningRecap, SelectedAppearance
from app.models.player_comparison import PlayerComparison


class MatchupAnalysis(BaseModel):
    """AI-generated batter vs pitcher matchup analysis."""
    batter_id: int
    batter_name: str
    pitcher_id: int
    pitcher_name: str
    
    # Historical stats if available
    career_at_bats: int = 0
    career_hits: int = 0
    career_home_runs: int = 0
    career_strikeouts: int = 0
    career_walks: int = 0
    career_avg: Optional[float] = None
    
    # AI-generated content
    advantage: str = Field(..., description="'batter', 'pitcher', or 'neutral'")
    confidence: float = Field(..., ge=0.0, le=1.0, description="Confidence in prediction")
    analysis: str = Field(..., description="Detailed matchup breakdown")
    key_factors: list[str] = Field(default_factory=list)
    prediction: str = Field(..., description="Expected outcome prediction")
    
    generated_at: datetime = Field(default_factory=datetime.utcnow)


class TeamMatchupAnalysis(BaseModel):
    """AI analysis for an upcoming or ongoing series/game."""
    home_team_id: int
    home_team_name: str
    away_team_id: int
    away_team_name: str
    
    # Context
    series_info: Optional[str] = None
    recent_history: Optional[str] = None
    
    # AI-generated content
    preview: str = Field(..., description="Game/series preview narrative")
    key_matchups: list[MatchupAnalysis] = Field(default_factory=list)
    x_factors: list[str] = Field(..., description="Potential game-changing elements")
    prediction: str
    prediction_confidence: float = Field(..., ge=0.0, le=1.0)
    
    generated_at: datetime = Field(default_factory=datetime.utcnow)


class AIGenerationRequest(BaseModel):
    """
    Base request model for AI content generation.
    Allows the frontend to control generation parameters.
    """
    max_tokens: int = Field(default=1024, ge=100, le=4096)
    temperature: float = Field(default=0.7, ge=0.0, le=1.0)
    regenerate: bool = Field(
        default=False, 
        description="Force regeneration even if cached result exists"
    )


class AIGenerationMetadata(BaseModel):
    """Metadata about an AI generation response."""
    model: str = DEFAULT_ANTHROPIC_MODEL
    tokens_used: int
    tokens_input: int = 0
    tokens_output: int = 0
    generation_time_ms: int
    cached: bool
    cache_key: Optional[str] = None


# ============================================================================
# Copilot Contract Models (v1) — Public Data Grounded AI
# ============================================================================


class Citation(BaseModel):
    """
    Source citation for grounded claims in a copilot response.
    
    Maps claims back to evidence: either retrieved documents or tool outputs.
    """
    source_id: str = Field(
        ..., 
        description="Unique ID for the source (URL, tool_name:result_id, etc.)"
    )
    source_type: str = Field(
        ..., 
        description="'document' (RAG), 'tool' (deterministic), or 'knowledge'"
    )
    title: str = Field(..., description="Source title or tool name")
    url: Optional[str] = Field(None, description="URL if document source")
    snippet: str = Field(
        ..., 
        description="Relevant excerpt supporting the claim (50-200 chars)"
    )
    section: Optional[str] = Field(None, description="Section/heading within source")
    chunk_id: Optional[str] = Field(
        None, description="Corpus passage ID (document citations only); matches rag_chunk_embeddings.chunk_id"
    )
    retrieval_method: Optional[Literal["lexical", "semantic", "hybrid"]] = Field(
        None, description="Search method that returned the passage (document citations only)"
    )


class ToolCall(BaseModel):
    """
    Record of a tool invocation in the orchestration flow.
    
    Tracks what was called, with what inputs, and the result state.
    """
    tool_name: str = Field(..., description="e.g., 'get_game_summary', 'get_player_stats'")
    input_summary: str = Field(
        ..., 
        description="Human-readable summary of tool inputs (e.g., 'playerId=545361, season=2024')"
    )
    success: bool = Field(..., description="Whether the tool call succeeded")
    error_message: Optional[str] = Field(None, description="Error details if failed")
    latency_ms: int = Field(..., description="Wall-clock execution time")
    cached: bool = Field(default=False, description="Whether result came from cache")


class ModelInfo(BaseModel):
    """Information about the LLM used for generation."""
    provider: str = Field(default="anthropic", description="e.g., 'anthropic', 'openai'")
    model_name: str = Field(default=DEFAULT_ANTHROPIC_MODEL)
    prompt_tokens: int = Field(default=0)
    completion_tokens: int = Field(default=0)
    total_tokens: int = Field(default=0)


class TimingInfo(BaseModel):
    """Latency breakdown by orchestration stage."""
    total_ms: int = Field(..., description="Total end-to-end latency")
    orchestration_ms: int = Field(
        default=0, 
        description="Time to decide routing (tool vs. RAG vs. hybrid)"
    )
    tools_ms: int = Field(default=0, description="Total tool execution time")
    retrieval_ms: int = Field(default=0, description="RAG retrieval time")
    model_ms: int = Field(default=0, description="LLM inference time")
    synthesis_ms: int = Field(
        default=0, 
        description="Time to format final response"
    )


class CopilotContext(BaseModel):
    """Explicit selectors only; incomplete context is left for clarification."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    game_pk: Optional[int] = Field(default=None, strict=True, gt=0)
    game_id: Optional[int] = Field(default=None, strict=True, gt=0)
    at_bat_index: Optional[int] = Field(default=None, strict=True, ge=0)
    team_id: Optional[int] = Field(default=None, strict=True, gt=0)
    player_id: Optional[int] = Field(default=None, strict=True, gt=0)
    season: Optional[int] = Field(default=None, strict=True, ge=1900, le=2100)
    comparison_season: Optional[int] = Field(default=None, strict=True, ge=1900, le=2100)
    split_type: Optional[Literal["season", "hitting", "pitching", "pitcher"]] = None
    start_date: Optional[str] = Field(default=None, strict=True)
    end_date: Optional[str] = Field(default=None, strict=True)

    @field_validator("start_date", "end_date")
    @classmethod
    def validate_date(cls, value: Optional[str]) -> Optional[str]:
        if value is not None:
            try:
                parsed = date.fromisoformat(value)
            except ValueError:
                raise ValueError("Dates must be valid YYYY-MM-DD strings") from None
            if parsed.isoformat() != value:
                raise ValueError("Dates must be valid YYYY-MM-DD strings")
        return value

    @model_validator(mode="after")
    def validate_comparison_selectors(self) -> Self:
        if self.comparison_season is not None:
            if self.player_id is None or self.season is None:
                raise ValueError("A comparison requires player_id and baseline season")
            if not self.season < self.comparison_season <= date.today().year:
                raise ValueError("Comparison seasons must be ordered, distinct, and not in the future")
            if self.split_type not in {None, "season", "hitting"} or self.start_date or self.end_date:
                raise ValueError("Comparisons support regular-season hitting only")
        return self

    @model_validator(mode="after")
    def validate_selectors_and_range(self) -> Self:
        if self.at_bat_index is not None and self.game_pk is None and self.game_id is None:
            raise ValueError("An appearance selection requires a game ID")
        if self.at_bat_index is not None and any(value is not None for value in (
            self.season, self.comparison_season, self.split_type, self.start_date, self.end_date,
        )):
            raise ValueError("An appearance selection cannot include season or date filters")
        if self.game_pk is not None and self.game_id is not None and self.game_pk != self.game_id:
            raise ValueError("Game aliases must refer to the same game")
        selectors = (
            self.game_pk is not None or self.game_id is not None,
            self.team_id is not None,
            self.player_id is not None,
        )
        if sum(selectors) > 1:
            raise ValueError("Use only one game, team, or player selector")
        if self.start_date is not None and self.end_date is not None:
            span = (date.fromisoformat(self.end_date) - date.fromisoformat(self.start_date)).days
            if not 0 <= span <= 366:
                raise ValueError("Date range must be ordered and span at most 366 days")
        return self


class CopilotRequest(BaseModel):
    """
    Request contract for the /copilot/query endpoint.
    
    Supports all three query classes: tool-only, rag-only, hybrid.
    """
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    query: str = Field(..., min_length=1, max_length=2000, description="User question or statement")
    context: Optional[CopilotContext] = Field(
        None,
        description="Optional context: game_id, team_id, player_id, season, etc."
    )
    mode: Literal["auto", "tool", "rag", "hybrid"] = Field(
        default="auto",
        description="'auto' (infer), 'tool', 'rag', or 'hybrid'"
    )
    session_id: Optional[str] = Field(
        None,
        max_length=128,
        description="Optional conversation metadata; never an authentication or quota identity"
    )
    max_tokens: int = Field(
        default=1024,
        ge=100,
        le=4096,
        description="Output token budget"
    )
    temperature: float = Field(
        default=0.7,
        ge=0.0,
        le=1.0,
        description="Sampling temperature"
    )

    @model_validator(mode="after")
    def validate_comparison_mode(self) -> Self:
        if self.context and self.context.at_bat_index is not None and self.mode not in {"auto", "tool"}:
            raise ValueError("Selected appearances require auto or tool mode")
        if self.context and self.context.comparison_season is not None and self.mode not in {"auto", "hybrid", "tool"}:
            raise ValueError("Player comparisons require auto, hybrid, or tool mode")
        return self


class CopilotResponse(BaseModel):
    """
    Response contract from the /copilot/query endpoint.
    
    Includes answer, evidence sources, tool invocations, and observability data.
    """
    status: Literal[
        "answered", "partial", "insufficient_evidence", "refused",
        "clarification_required", "unavailable",
    ] = "answered"
    reason: Optional[str] = None
    game_evidence: Optional[GameScoringSnapshot] = Field(
        default=None, description="Bounded game snapshot for contextual auto-mode scoring questions",
    )
    inning_evidence: Optional[InningRecap] = None
    appearance_evidence: Optional[SelectedAppearance] = None
    player_comparison: Optional[PlayerComparison] = Field(
        default=None, description="Typed regular-season hitting snapshots and deterministic differences",
    )
    policy_tokens: int = Field(
        default=0, ge=0, description="Policy classifier tokens, separate from generation tokens"
    )
    request_id: str = Field(
        ..., 
        description="Unique ID for trace correlation"
    )
    answer: str = Field(
        ..., 
        description="Final natural-language response to user query"
    )
    citations: list[Citation] = Field(
        default_factory=list,
        description="Sources and evidence backing claims"
    )
    tools_used: list[ToolCall] = Field(
        default_factory=list,
        description="All tool invocations during orchestration"
    )
    model_info: ModelInfo = Field(
        ..., 
        description="LLM metadata (tokens, model, provider)"
    )
    timing: TimingInfo = Field(
        ..., 
        description="Latency breakdown by stage"
    )
    confidence: str = Field(
        default="medium",
        description="'high', 'medium', 'low' — sufficiency of evidence"
    )
    warnings: list[str] = Field(
        default_factory=list,
        description="Fallback notes, uncertainty flags, partial-data signals"
    )
    query_mode: str = Field(
        ..., 
        description="Route taken: 'tool', 'rag', or 'hybrid'"
    )
    generated_at: datetime = Field(default_factory=datetime.utcnow)
