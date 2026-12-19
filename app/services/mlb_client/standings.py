"""
Standings-related MLB API endpoints.

Handles division and league standings.
"""

from enum import Enum
from typing import Any

import httpx

from app.league_metadata import MLB_LEAGUE_IDS
from app.services.memory_cache import cached_league_standings, cached_standings
from app.services.mlb_client.base import BaseMLBClient, get_ssl_context

class StandingsView(str, Enum):
    """Available standings view presets."""
    DIVISION = "division"      # Divisional standings (default)
    MLB = "mlb"                # Full league ranking
    PRESEASON = "preseason"    # Spring training
    WILDCARD = "wildcard"      # Wild card race


# Preset configurations for each view
_VIEW_CONFIGS: dict[StandingsView, dict[str, str]] = {
    StandingsView.DIVISION: {
        "standingsView": "division",
        "standingsTypes": "regularSeason",
    },
    StandingsView.MLB: {
        "standingsView": "sport",
        "standingsTypes": "regularSeason",
    },
    StandingsView.PRESEASON: {
        "standingsView": "sport",
        "standingsTypes": "springTraining",
    },
    StandingsView.WILDCARD: {
        "standingsView": "league",
        "standingsTypes": "wildCard",
    },
}


class StandingsMixin(BaseMLBClient):
    """Mixin providing standings-related API methods."""

    async def get_regular_season_standings(self, year: int) -> dict[str, Any]:
        """Raw Stats API ranks for postseason; independent of BDF and its cache."""
        return await self._get("/standings", params={
            "leagueId": MLB_LEAGUE_IDS,
            "season": year,
            "standingsTypes": "regularSeason",
        })

    # BDF transform API for pre-processed standings data
    _BDF_STANDINGS_URL = "https://bdfed.stitch.mlbinfra.com/bdfed/transform-mlb-standings"

    @cached_league_standings
    async def get_league_standings(self, season: int) -> dict[str, Any]:
        """Stats API regular-season standings for both leagues, with each team's division."""
        return await self._get(
            "/standings",
            params={
                "leagueId": "103,104",
                "season": season,
                "standingsTypes": "regularSeason",
                "hydrate": "team(division)",
            },
        )

    @cached_standings
    async def get_standings(
        self, 
        year: int, 
        view: StandingsView = StandingsView.DIVISION,
    ) -> dict[str, Any]:
        """
        Fetch MLB standings for a season.

        Uses MLB's internal transform API which returns pre-processed
        standings data.

        Args:
            year: Season year (e.g., 2024)
            view: Standings view preset (division, mlb, preseason, wildcard)

        Returns:
            Standings data including structure and team records.
        """
        config = _VIEW_CONFIGS[view]
        
        params = {
            "splitPcts": "false",
            "numberPcts": "false",
            "standingsView": config["standingsView"],
            "sortTemplate": "3",
            "season": str(year),
            "leagueIds": ["103", "104"],
            "standingsTypes": config["standingsTypes"],
            "hydrateAlias": "noSchedule",
            "sortDivisions": "201,202,200,204,205,203",
            "sortLeagues": "103,104,115,114",
            "sortSports": "1",
        }

        async with httpx.AsyncClient(
            timeout=30.0, verify=get_ssl_context()
        ) as client:
            response = await client.get(self._BDF_STANDINGS_URL, params=params)
            response.raise_for_status()
            return response.json()
