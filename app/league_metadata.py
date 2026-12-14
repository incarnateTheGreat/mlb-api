"""Dependency-free, immutable MLB league identities shared by API domains."""

from typing import Literal, NamedTuple

LEAGUE_AL = 103
LEAGUE_NL = 104


class MlbLeague(NamedTuple):
    id: int
    abbreviation: Literal["AL", "NL"]
    name: str


MLB_LEAGUES = (
    MlbLeague(LEAGUE_AL, "AL", "American League"),
    MlbLeague(LEAGUE_NL, "NL", "National League"),
)
MLB_LEAGUE_IDS = ",".join(str(league.id) for league in MLB_LEAGUES)
