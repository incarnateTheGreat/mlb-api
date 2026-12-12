"""Opt-in upstream consistency audits; never a substitute for frozen parity fixtures."""

import asyncio
import os
from datetime import datetime, timezone

import pytest

from app.league_metadata import MLB_LEAGUES
from app.services.mlb_client import MLBStatsClient
from app.services.postseason.normalize import normalize_postseason
from app.services.postseason.seeds import add_postseason_seeds

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("POSTSEASON_LIVE_AUDIT") != "1", reason="Set POSTSEASON_LIVE_AUDIT=1 for read-only MLB audits"),
]


async def test_all_completed_postseason_normalization():
    now = datetime.now(timezone.utc)
    client = MLBStatsClient()
    issues = []
    try:
        for year in range(1903, now.year):
            if year in (1904, 1994):
                continue
            async with asyncio.timeout(12):
                payload = await client.get_postseason_series(year)
            bracket = normalize_postseason(year, payload, now)
            if bracket.state != "ready" or bracket.champion is None:
                issues.append((year, bracket.state, bracket.notices))
            await asyncio.sleep(0.2)
    finally:
        await client.close()
    assert not issues, issues


async def test_seed_coverage_since_2000():
    now = datetime.now(timezone.utc)
    client = MLBStatsClient()
    issues, incomplete = [], []
    try:
        for year in range(2000, now.year + 1):
            async with asyncio.timeout(12):
                payload = await client.get_postseason_series(year)
            bracket = normalize_postseason(year, payload, now)
            if bracket.state != "ready" or bracket.champion is None:
                incomplete.append((year, bracket.state))
                await asyncio.sleep(0.2)
                continue
            await asyncio.sleep(0.2)
            async with asyncio.timeout(12):
                standings = await client.get_regular_season_standings(year)
            add_postseason_seeds(bracket, standings)
            expected = 4
            if year == 2020:
                expected = 8
            elif year >= 2022:
                expected = 6
            elif year >= 2012:
                expected = 5
            seeds = {}
            for league in MLB_LEAGUES:
                teams = {team.id: team.seed for series in bracket.series if series.league == league.abbreviation for team in series.teams}
                if len(teams) != expected or set(teams.values()) != set(range(1, expected + 1)):
                    issues.append((year, league.abbreviation, teams))
                seeds.update(teams)
            appearances = [team for series in bracket.series for team in series.teams]
            appearances += [team for series in bracket.series for game in series.games for team in (game.home, game.away) if team]
            appearances.append(bracket.champion)
            if any(team.seed is None or team.seed != seeds.get(team.id) for team in appearances):
                issues.append((year, "seed propagation"))
            await asyncio.sleep(0.2)
    finally:
        await client.close()
    print("Incomplete seasons (not assigned invented seeds):", incomplete)
    assert not issues, issues
