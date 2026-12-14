"""Version-one normalized postseason wire contract (serialized in camelCase)."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool
from pydantic.alias_generators import to_camel

PostseasonLeague = Literal["AL", "NL"]
PostseasonRound = Literal["F", "D", "L", "W"]
PositiveInt = Annotated[int, Field(gt=0, strict=True)]
NonnegativeInt = Annotated[int, Field(ge=0, strict=True)]


class PostseasonModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")


class PostseasonLeagueMetadata(PostseasonModel):
    id: Literal[103, 104]
    abbreviation: PostseasonLeague
    name: str


class PostseasonTeam(PostseasonModel):
    id: PositiveInt
    name: str = Field(min_length=1)
    seed: PositiveInt | None = None


class PostseasonBases(PostseasonModel):
    first: StrictBool
    second: StrictBool
    third: StrictBool


class PostseasonGame(PostseasonModel):
    id: PositiveInt
    number: NonnegativeInt
    date: str | None
    start_time: str | None = None
    away: PostseasonTeam | None
    home: PostseasonTeam | None
    away_score: NonnegativeInt | None
    home_score: NonnegativeInt | None
    status: str
    inning_label: str | None = None
    bases: PostseasonBases | None = None
    balls: Annotated[int, Field(ge=0, le=4, strict=True)] | None = None
    strikes: Annotated[int, Field(ge=0, le=3, strict=True)] | None = None
    outs: Annotated[int, Field(ge=0, le=3, strict=True)] | None = None
    final: bool
    live: bool
    tie: bool
    winner_id: PositiveInt | None
    if_necessary: bool
    has_game_feed: bool


class PostseasonSeries(PostseasonModel):
    id: str
    round: PostseasonRound
    league: PostseasonLeague | None
    title: str
    best_of: PositiveInt
    teams: list[PostseasonTeam] = Field(default_factory=list)
    wins: dict[str, NonnegativeInt] = Field(default_factory=dict)
    games: list[PostseasonGame] = Field(default_factory=list)
    winner_id: PositiveInt | None = None
    next_series_id: str | None = None
    placeholder: bool = True


class PostseasonRoundFormat(PostseasonModel):
    round: PostseasonRound
    title: str
    per_league: NonnegativeInt
    best_of: PositiveInt


class PostseasonFormat(PostseasonModel):
    description: str
    rounds: list[PostseasonRoundFormat]
    no_postseason: str | None = None


class PostseasonQualifier(PostseasonModel):
    league: PostseasonLeague
    team: PostseasonTeam


class PostseasonBracket(PostseasonModel):
    schema_version: Literal[1] = 1
    year: int = Field(ge=1903)
    leagues: list[PostseasonLeagueMetadata]
    format: PostseasonFormat
    series: list[PostseasonSeries]
    qualifiers: list[PostseasonQualifier] = Field(default_factory=list)
    notices: list[str] = Field(default_factory=list)
    state: Literal["ready", "pending", "partial", "unavailable", "none"]
    champion: PostseasonTeam | None = None
    has_live_games: bool = False
    fetched_at: str
