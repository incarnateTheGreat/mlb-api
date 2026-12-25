"""Response contract models for frontend-consumed endpoints.

These models intentionally validate only required shape while allowing
extra fields, so upstream MLB payload richness is preserved.
"""

from typing import Any

from pydantic import BaseModel, ConfigDict


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="allow")


class ScheduleDateEntry(ContractModel):
    date: str
    games: list[Any]


class ScheduleRangeResponseContract(ContractModel):
    dates: list[ScheduleDateEntry]


class DailyScheduleResponseContract(ContractModel):
    ALGames: list[Any]
    NLGames: list[Any]
    WBCGames: list[Any]
    isPostSeason: bool
    completedGames: int


class ScheduleRawResponseContract(ContractModel):
    dates: list[Any]


class StandingsResponseContract(ContractModel):
    standingsData: dict[str, Any] | list[Any]
    year: int
    lastUpdated: str


class TeamDetailedResponseContract(ContractModel):
    team: dict[str, Any]
    roster: list[Any]
    coaches: list[Any]


class DivisionRacePoint(ContractModel):
    date: str
    wins: int
    losses: int


class DivisionRaceTeam(ContractModel):
    team_id: int
    name: str
    team_name: str
    abbreviation: str
    wins: int
    losses: int
    points: list[DivisionRacePoint]


class DivisionRaceDivision(ContractModel):
    id: int
    name: str
    short_name: str


class DivisionRaceResponseContract(ContractModel):
    season: int
    division: DivisionRaceDivision
    through: str | None
    teams: list[DivisionRaceTeam]


class WinProbabilityPlay(ContractModel):
    at_bat_index: int | None
    inning: int | None
    half: str | None
    home_win_probability: float
    home_win_probability_added: float
    event: str | None
    description: str | None
    away_score: int | None
    home_score: int | None
    is_scoring_play: bool


class WinProbabilityResponseContract(ContractModel):
    game_id: int
    plays: list[WinProbabilityPlay]
