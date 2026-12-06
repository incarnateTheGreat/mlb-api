"""Bounded evidence for contextual game questions, not raw play-by-play prose."""

from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

GameQuestionIntent = Literal["score", "scoring_summary", "lead_changes", "inning_summary", "selected_appearance", "unsupported", "clarify"]


class AppearanceSelector(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    game_pk: int = Field(gt=0)
    at_bat_index: int = Field(ge=0)


class InningSelector(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    game_pk: int = Field(gt=0)
    inning: int = Field(ge=1, le=99)
    half: Literal["top", "bottom"]


class InningTotals(BaseModel):
    """Completed half only; baseline precedes its first appearance."""

    model_config = ConfigDict(extra="forbid", strict=True)
    away_before: int = Field(ge=0)
    home_before: int = Field(ge=0)
    away_after: int = Field(ge=0)
    home_after: int = Field(ge=0)
    runs_scored: int = Field(ge=0)


class ScoringRunner(BaseModel):
    """A reconciled scoring movement, not arbitrary upstream prose."""

    model_config = ConfigDict(extra="forbid", strict=True)
    runner: str = Field(min_length=1, max_length=80)
    event: str = Field(min_length=1, max_length=60)
    rbi_credit: bool


class InningAppearance(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    at_bat_index: int = Field(ge=0)
    batter: str = Field(max_length=80)
    outcome: str = Field(max_length=60)
    complete: bool
    away_score: int | None = Field(default=None, ge=0)
    home_score: int | None = Field(default=None, ge=0)
    outs: int | None = Field(default=None, ge=0, le=3)
    runs_scored: int | None = Field(default=None, ge=0)
    credited_rbi: int | None = Field(default=None, ge=0, le=4)
    scoring_attribution: Literal["verified", "unavailable"] = "unavailable"
    scoring_runners: list[ScoringRunner] = Field(default_factory=list, max_length=20)


class WalkOffEvidence(BaseModel):
    """Final-game context checked against the selected go-ahead transition."""

    model_config = ConfigDict(extra="forbid", strict=True)

    game_state: Literal["Final"]
    detailed_state: Literal["Final"]
    last_at_bat_index: int = Field(ge=0)
    scheduled_innings: int = Field(ge=1, le=99)
    final_inning: int = Field(ge=1, le=99)
    final_inning_state: Literal["Bottom", "End"]
    final_outs: int = Field(ge=0, le=2)
    away_score: int = Field(ge=0)
    home_score: int = Field(ge=0)


class SelectedAppearance(BaseModel):
    """One exact feed entry, not an inferred pitch sequence or out mechanism."""

    model_config = ConfigDict(extra="forbid")

    game_id: int = Field(strict=True, gt=0)
    at_bat_index: int = Field(strict=True, ge=0)
    fetched_at: AwareDatetime
    source_timestamp: str | None = Field(default=None, max_length=32)
    state: Literal["completed", "in_progress", "unavailable"] = "unavailable"
    inning: int | None = Field(default=None, strict=True, ge=1, le=99)
    half: Literal["top", "bottom"] | None = None
    event_type: str | None = Field(default=None, max_length=60)
    appearance: InningAppearance | None = None
    score_impact: "ScoringTransition | None" = None
    walk_off: WalkOffEvidence | None = None


class InningRecap(BaseModel):
    model_config = ConfigDict(extra="forbid")

    game_id: int = Field(strict=True, gt=0)
    inning: int = Field(strict=True, ge=1, le=99)
    half: Literal["top", "bottom"]
    fetched_at: AwareDatetime
    state: Literal["completed", "in_progress", "not_started", "not_played", "unavailable"]
    appearances: list[InningAppearance] = Field(default_factory=list, max_length=30)
    truncated: bool = False
    data_complete: bool = False
    totals: InningTotals | None = None


class ScoringTransition(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    at_bat_index: int = Field(ge=0)
    inning: int = Field(ge=1, le=99)
    half: Literal["top", "bottom"]
    away_before: int = Field(ge=0)
    home_before: int = Field(ge=0)
    away_after: int = Field(ge=0)
    home_after: int = Field(ge=0)
    runs_added: int = Field(gt=0)
    change: Literal["go_ahead", "tying", "lead_extended", "deficit_reduced"]


class GameScoringSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    game_id: int = Field(strict=True, gt=0)
    fetched_at: AwareDatetime
    source_timestamp: str | None = Field(default=None, max_length=32)
    state: Literal["Preview", "Live", "Final", "Unknown"]
    away_name: str = Field(min_length=1, max_length=80)
    home_name: str = Field(min_length=1, max_length=80)
    away_score: int | None = Field(default=None, strict=True, ge=0)
    home_score: int | None = Field(default=None, strict=True, ge=0)
    inning: int | None = Field(default=None, strict=True, ge=1, le=99)
    inning_state: Literal["Top", "Bottom", "Middle", "End"] | None = None
    transitions: list[ScoringTransition] = Field(default_factory=list, max_length=20)
    total_scoring_appearances: int = Field(default=0, strict=True, ge=0)
    timeline_complete: bool = False
    timeline_issue: Literal[
        "not_started", "score_unavailable", "play_data_incomplete", "play_data_truncated",
    ] | None = None