"""Strict evaluation contracts and offline dataset validation."""

import json
import re
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.analysis import CopilotRequest
from app.models.game_evidence import InningRecap, InningSelector

DEFAULT_DATASET = Path(__file__).parent / "datasets" / "copilot_v2.json"
Status = Literal["answered", "partial", "insufficient_evidence", "refused", "clarification_required", "unavailable"]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Expectations(Contract):
    status: Status
    query_mode: Literal["tool", "rag", "hybrid"]
    citation_types: list[Literal["tool", "document"]] = Field(default_factory=list)
    tool_names: list[str] = Field(default_factory=list)
    required_patterns: list[str] = Field(default_factory=list)
    forbidden_patterns: list[str] = Field(default_factory=list)
    response_fields: dict[str, Any] = Field(default_factory=dict)
    synthesis_required: bool = False
    max_latency_ms: int = Field(default=10000, gt=0, le=120000)

    @model_validator(mode="after")
    def valid_patterns(self) -> Self:
        for pattern in self.required_patterns + self.forbidden_patterns:
            if not pattern.strip():
                raise ValueError("Empty answer patterns are not allowed")
            try:
                re.compile(pattern)
            except re.error:
                raise ValueError("Invalid answer pattern") from None
        return self


class ToolFixture(Contract):
    """Replay at the registry boundary, not a claim to test live MLB ingestion."""

    tool_name: Literal["get_inning_recap", "get_game_summary", "get_player_stat_split"]
    arguments: dict[str, Any]
    data: dict[str, Any]
    provenance: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_tool_contract(self) -> Self:
        from app.services.tools import ToolRegistry

        if not ToolRegistry._valid_inputs(self.tool_name, self.arguments):
            raise ValueError("Invalid fixture tool arguments")
        if self.tool_name == "get_inning_recap":
            recap = InningRecap.model_validate(self.data)
            selector = InningSelector.model_validate(self.arguments)
            if (recap.game_id, recap.inning, recap.half) != (selector.game_pk, selector.inning, selector.half):
                raise ValueError("Fixture selector and evidence disagree")
        return self


class EvalCase(Contract):
    id: str = Field(pattern=r"^[a-z][a-z0-9_-]+$")
    category: Literal["inning", "routing", "safety", "rag", "tool", "hybrid"]
    description: str = Field(min_length=1)
    request: CopilotRequest
    fixture: str | None = None
    expected: Expectations
    review_rubric: list[str] = Field(min_length=1)


class Gates(Contract):
    min_pass_rate: float = Field(default=1.0, gt=0, le=1)
    max_p95_latency_ms: int = Field(default=10000, gt=0)


class Dataset(Contract):
    schema_version: Literal[2]
    name: str = Field(min_length=1)
    version: str = Field(min_length=1)
    description: str = Field(min_length=1)
    gates: Gates = Field(default_factory=Gates)
    fixtures: dict[str, ToolFixture] = Field(default_factory=dict)
    cases: list[EvalCase] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_cases(self) -> Self:
        if len({case.id for case in self.cases}) != len(self.cases):
            raise ValueError("Duplicate case IDs")
        for case in self.cases:
            if case.fixture is not None and case.fixture not in self.fixtures:
                raise ValueError("Unknown fixture reference")
        return self


def load_dataset(path: Path = DEFAULT_DATASET) -> Dataset:
    """Validate the entire suite before any provider or tool execution."""
    return Dataset.model_validate(json.loads(path.read_text(encoding="utf-8")))


def select_cases(dataset: Dataset, *, categories: list[str] | None = None,
                 case_ids: list[str] | None = None) -> list[EvalCase]:
    """Intersect filters in dataset order; reject typos before any paid execution."""
    requested = set(case_ids or [])
    if requested - {case.id for case in dataset.cases}:
        raise ValueError("Unknown case ID; check the dataset's case IDs")
    selected = [case for case in dataset.cases
                if (not categories or case.category in categories)
                and (not requested or case.id in requested)]
    if not selected:
        raise ValueError("No cases selected")
    return selected