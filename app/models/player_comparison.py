"""Typed, fixed-scope hitting evidence; decimal rates serialize as strings."""

from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationInfo, field_validator, model_validator

PlayerComparisonIntent = Literal["compare", "ops_change", "unsupported", "clarify"]
RateMetric = Literal["avg", "obp", "slg", "ops"]
CountMetric = Literal["plate_appearances", "at_bats", "hits", "home_runs", "walks"]
Rate = Annotated[str, Field(strict=True, pattern=r"^[0-5]\.\d{3}$")]
Count = Annotated[int, Field(strict=True, ge=0, le=10000)]


class HittingSeason(BaseModel):
    model_config = ConfigDict(extra="forbid")

    player_id: int = Field(strict=True, gt=0)
    season: int = Field(strict=True, ge=1900, le=2100)
    group: Literal["hitting"] = "hitting"
    game_type: Literal["R"] = "R"
    sport_id: Literal[1] = 1
    fetched_at: AwareDatetime
    status: Literal["available", "missing", "ambiguous", "invalid", "unavailable"]
    avg: Rate | None = None
    obp: Rate | None = None
    slg: Rate | None = None
    ops: Rate | None = None
    plate_appearances: Count | None = None
    at_bats: Count | None = None
    hits: Count | None = None
    home_runs: Count | None = None
    walks: Count | None = None

    @field_validator("avg", "obp", "slg", "ops")
    @classmethod
    def validate_rate_bound(cls, value: str | None, info: ValidationInfo) -> str | None:
        maximums = {"avg": 1, "obp": 1, "slg": 4, "ops": 5}
        if value is not None and Decimal(value) > maximums[info.field_name]:
            raise ValueError("Rate outside metric range")
        return value

    @model_validator(mode="after")
    def validate_season_values(self) -> Self:
        rates = (self.avg, self.obp, self.slg, self.ops)
        counts = (self.plate_appearances, self.at_bats, self.hits, self.home_runs, self.walks)
        if self.status != "available" and any(value is not None for value in (*rates, *counts)):
            raise ValueError("Unavailable season cannot carry statistical values")
        if self.plate_appearances == 0 and any(value is not None for value in rates):
            raise ValueError("Zero plate appearances cannot have measured rates")
        if self.at_bats == 0 and any(value is not None for value in (self.avg, self.slg, self.ops)):
            raise ValueError("Zero at-bats cannot have AVG, SLG, or OPS")
        pairs = ((self.hits, self.at_bats), (self.home_runs, self.hits),
                 (self.at_bats, self.plate_appearances), (self.walks, self.plate_appearances))
        if any(left is not None and right is not None and left > right for left, right in pairs):
            raise ValueError("Inconsistent season counts")
        if self.ops is not None and self.obp is not None and self.slg is not None:
            if abs(Decimal(self.ops) - Decimal(self.obp) - Decimal(self.slg)) > Decimal("0.002"):
                raise ValueError("Inconsistent rounded OPS components")
        return self


class PlayerComparison(BaseModel):
    model_config = ConfigDict(extra="forbid")

    player_id: int = Field(strict=True, gt=0)
    baseline: HittingSeason
    comparison: HittingSeason
    rate_deltas: dict[RateMetric, Annotated[str, Field(pattern=r"^[+-]\d\.\d{3}$")]]
    count_deltas: dict[CountMetric, int]
    complete: bool