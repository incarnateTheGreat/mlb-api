"""Pre-game storylines: what is at stake, as template text plus chart-ready series."""

from typing import Literal, Optional

from pydantic import BaseModel, Field

StorylineKind = Literal["race", "form", "season_series", "starter_form"]
Stakes = Literal["high", "medium", "low"]
SeriesUnit = Literal["games_over_500", "run_margin", "series_lead", "earned_runs"]


class SeriesPoint(BaseModel):
    """One chart point. Points are in game order; a doubleheader repeats a date."""
    date: str
    value: float


class StorySeries(BaseModel):
    label: str
    subject_id: Optional[int] = Field(None, description="Team id, or player id for starter_form")
    unit: SeriesUnit
    points: list[SeriesPoint] = Field(default_factory=list)


class Storyline(BaseModel):
    kind: StorylineKind
    stakes: Stakes
    headline: str
    facts: list[str] = Field(description="Every number the headline or narrative may cite")
    series: list[StorySeries] = Field(default_factory=list)


class StoryTeam(BaseModel):
    team_id: int
    team_name: str


class PreviewStory(BaseModel):
    game_id: int
    game_date: Optional[str] = None
    status: Optional[str] = None
    away: StoryTeam
    home: StoryTeam
    storylines: list[Storyline] = Field(description="Highest stakes first")
    narrative: Optional[str] = None
    narrative_source: Optional[Literal["model", "template"]] = None
