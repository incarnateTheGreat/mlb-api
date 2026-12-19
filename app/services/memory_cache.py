"""
In-memory caching for MLB API responses.

Uses cachetools TTLCache for fast, automatic expiration.
This avoids the extra network hop penalty when proxying MLB API calls.

Key differences from the Postgres cache:
- In-memory: Much faster (nanoseconds vs milliseconds)
- Not persistent: Lost on restart
- Per-instance: Not shared across workers
- Copy on read: a caller mutating its result cannot corrupt the cached entry
- Shared misses: concurrent requests for the same missing key make one
  upstream call (see _shared_fetch)

Use this for:
- High-frequency read-only data (game feeds during live games)
- Data that changes frequently (live scores every 10s)
- Reducing MLB API rate limit pressure

Use Postgres cache (CacheService) for:
- Expensive-to-compute data (AI summaries)
- Data that should survive restarts
- Shared state across multiple workers
"""

import asyncio
import copy
import hashlib
import json
from dataclasses import asdict, dataclass
from functools import partial, wraps
from typing import Any, Awaitable, Callable, Optional, TypeVar

import orjson
from cachetools import TTLCache

# Type variable for generic function return types
T = TypeVar("T")


# ============================================================================
# Cache Instances
# ============================================================================

# Game feed cache: 10 second TTL, max 500 games
# Short TTL because live game data updates frequently
_game_feed_cache: TTLCache = TTLCache(maxsize=500, ttl=10)

# Game feed JSON bytes cache: pre-serialized for fast HTTP responses
# Avoids re-serializing multi-MB payloads on every request
_game_feed_bytes_cache: TTLCache = TTLCache(maxsize=500, ttl=10)

# Game content cache: 90 second TTL, max 200 games
# Shorter TTL so new highlights appear within ~1.5 minutes
_game_content_cache: TTLCache = TTLCache(maxsize=200, ttl=90)

# Schedule cache: 2 minute TTL, max 50 entries
# Longer TTL acceptable since schedule changes are rare
_schedule_cache: TTLCache = TTLCache(maxsize=50, ttl=120)

# Player cache: 10 min TTL
_player_cache: TTLCache = TTLCache(maxsize=200, ttl=600)

# Standings cache: 5 min TTL, max 20 entries (one per year)
# Standings only update once per day's games complete
_standings_cache: TTLCache = TTLCache(maxsize=20, ttl=300)

# Teams cache: 5 min TTL, max 50 entries
# Team info with standings rarely changes mid-game
_teams_cache: TTLCache = TTLCache(maxsize=50, ttl=300)

# Matchup cache: 30 min TTL, max 200 entries
# AI-generated matchup analyses are expensive and don't change quickly
_matchup_cache: TTLCache = TTLCache(maxsize=200, ttl=1800)

# Gamelogs cache: 2 min TTL, max 200 entries
# Short TTL because gamelogs include live game data that updates during games
_gamelogs_cache: TTLCache = TTLCache(maxsize=200, ttl=120)

# Final boxscore cache: 1 hour TTL, max 100 games
# Only for games already Final, whose boxscores no longer change. The preview
# reads one per club to fall back to that club's last batting order.
_final_boxscore_cache: TTLCache = TTLCache(maxsize=100, ttl=3600)

# Every cache, keyed by the name reported in get_cache_stats().
_REGIONS: dict[str, TTLCache] = {
    "game_feed": _game_feed_cache,
    "game_feed_bytes": _game_feed_bytes_cache,
    "game_content": _game_content_cache,
    "schedule": _schedule_cache,
    "player": _player_cache,
    "standings": _standings_cache,
    "teams": _teams_cache,
    "matchup": _matchup_cache,
    "gamelogs": _gamelogs_cache,
    "final_boxscore": _final_boxscore_cache,
}


# ============================================================================
# Cache Decorators
# ============================================================================

def _make_cache_key(*args, **kwargs) -> str:
    """Create a stable cache key from function arguments."""
    # Combine args and kwargs into a hashable string
    key_data = json.dumps({"args": args, "kwargs": kwargs}, sort_keys=True, default=str)
    # MD5 is used purely to shorten a cache key, never to protect anything.
    # usedforsecurity=False documents that intent and keeps this working on
    # FIPS-restricted builds, where the plain constructor raises.
    return hashlib.md5(key_data.encode(), usedforsecurity=False).hexdigest()


@dataclass
class _Counters:
    hits: int = 0  # served from the cache
    misses: int = 0  # started an upstream fetch
    coalesced: int = 0  # joined a fetch already in flight for the same key
    errors: int = 0  # fetches that raised; failures are never cached


_counters: dict[str, _Counters] = {name: _Counters() for name in _REGIONS}
_inflight: dict[tuple[str, str], asyncio.Task] = {}
_MISSING = object()


def _lookup(region: str, key: str) -> Any:
    # .get() rather than `in` then [] so an entry expiring in between cannot raise.
    value = _REGIONS[region].get(key, _MISSING)
    if value is not _MISSING:
        _counters[region].hits += 1
    return value


async def _fill(region: str, key: str, fetch: Callable[[], Awaitable[Any]]) -> Any:
    try:
        value = await fetch()
    except Exception:
        _counters[region].errors += 1
        raise
    _REGIONS[region][key] = value
    return value


def _release(region: str, key: str, task: asyncio.Task) -> None:
    if _inflight.get((region, key)) is task:
        del _inflight[(region, key)]
    if not task.cancelled():
        # Retrieve the outcome so a failure nobody awaited is not reported as unhandled.
        task.exception()


async def _shared_fetch(region: str, key: str, fetch: Callable[[], Awaitable[Any]]) -> Any:
    """Run one upstream fetch per missing key; concurrent callers await the same task."""
    loop = asyncio.get_running_loop()
    task = _inflight.get((region, key))
    # A task from another event loop (tests use a fresh loop per test) cannot be awaited here.
    if task is not None and task.get_loop() is loop:
        _counters[region].coalesced += 1
    else:
        _counters[region].misses += 1
        task = loop.create_task(_fill(region, key, fetch))
        _inflight[(region, key)] = task
        task.add_done_callback(partial(_release, region, key))
    # Shielded so one caller's cancellation (disconnect, timeout) does not
    # cancel the fetch other callers are waiting on.
    return await asyncio.shield(task)


async def _get_or_fetch(region: str, key: str, fetch: Callable[[], Awaitable[Any]]) -> Any:
    value = _lookup(region, key)
    if value is _MISSING:
        value = await _shared_fetch(region, key, fetch)
    # Each caller gets its own copy, so mutating a result cannot change what
    # the next request reads.
    return copy.deepcopy(value)


def _cached(region: str, key: Callable[..., str]) -> Callable[[Callable[..., T]], Callable[..., T]]:
    """Cache an async client method; `key` receives the method's arguments without self."""
    def decorator(func: Callable[..., T]) -> Callable[..., T]:
        @wraps(func)
        async def wrapper(self, *args, **kwargs):
            return await _get_or_fetch(
                region, key(*args, **kwargs), lambda: func(self, *args, **kwargs)
            )
        return wrapper
    return decorator


def cached_game_feed(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache game feed API calls.
    
    Short 10-second TTL for live game data that updates frequently.
    """
    return _cached("game_feed", lambda game_id, *_, **__: f"feed:{game_id}")(func)


async def get_or_fetch_game_feed_bytes(
    game_id: int, fetch: Callable[[], Awaitable[dict]]
) -> tuple[bytes, bool]:
    """
    Pre-serialized game feed JSON for the /feed endpoint, and whether it was cached.
    
    Serializing a multi-MB payload once with orjson avoids repeating it on
    every request. Bytes are immutable, so no copy is needed, and concurrent
    misses share one upstream fetch.
    """
    key = f"feed_bytes:{game_id}"
    cached = _lookup("game_feed_bytes", key)
    if cached is not _MISSING:
        return cached, True

    async def load() -> bytes:
        return orjson.dumps(await fetch())

    return await _shared_fetch("game_feed_bytes", key, load), False


def cached_game_content(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache game content (videos/articles) API calls.
    
    5-minute TTL since highlights don't change as frequently.
    """
    return _cached("game_content", lambda game_id, *_, **__: f"content:{game_id}")(func)


def cached_schedule(ttl_override: Optional[int] = None):
    """
    Decorator to cache schedule API calls.
    
    Args:
        ttl_override: Optional TTL in seconds (uses default 30s if not provided)
    """
    return _cached(
        "schedule", lambda *args, **kwargs: f"schedule:{_make_cache_key(*args, **kwargs)}"
    )


def cached_player(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache player bio API calls.
    
    10-minute TTL since player bios rarely change.
    """
    return _cached("player", lambda player_id, *_, **__: f"player:{player_id}")(func)


def cached_player_stats(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache player stats API calls.
    
    Includes season in cache key since stats differ by year.
    """
    return _cached(
        "player",
        lambda player_id, season, *args, **kwargs: (
            f"player_stats:{player_id}:{season}:{_make_cache_key(*args, **kwargs)}"
        ),
    )(func)


def cached_batter_vs_pitcher(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache career batter-vs-pitcher splits.

    Career head-to-head totals only move when the two players actually
    face each other, so the 10-minute player TTL is generous here.
    """
    return _cached(
        "player", lambda batter_id, pitcher_id, *_, **__: f"h2h:{batter_id}:{pitcher_id}"
    )(func)


def cached_platoon_splits(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache vs-LHP/vs-RHP platoon splits.

    Season-long splits barely move game to game, so these share the
    10-minute player cache.
    """
    return _cached(
        "player",
        lambda player_id, season, group="hitting", *_, **__: (
            f"platoon:{player_id}:{season}:{group}"
        ),
    )(func)


def cached_hot_cold_zones(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache a batter's season hot/cold zones.

    Season-long zone splits barely move game to game, so these share the
    10-minute player cache.
    """
    @wraps(func)
    async def wrapper(self, player_id: int, season: int, stat: str = "battingAverage") -> T:
        cache_key = f"hot_cold_zones:{player_id}:{season}:{stat}"

        if cache_key in _player_cache:
            return _player_cache[cache_key]

        result = await func(self, player_id, season, stat)
        _player_cache[cache_key] = result
        return result

    return wrapper


def cached_player_profile(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache player profile API calls.
    
    10-minute TTL for full profile with career stats.
    """
    return _cached("player", lambda player_id, *_, **__: f"player_profile:{player_id}")(func)


def cached_player_gamelogs(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache player game logs API calls.
    
    2-minute TTL because gamelogs include live game data that updates
    during games. Cache key includes player_id, season, month, and game_type.
    """
    return _cached(
        "gamelogs",
        lambda player_id, season, month=None, game_type="R", *_, **__: (
            f"gamelogs:{player_id}:{season}:{month}:{game_type}"
        ),
    )(func)


def cached_standings(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache standings API calls.
    
    5-minute TTL since standings only change after games complete.
    Cache key includes both year and view to handle different standings types.
    """
    return _cached(
        "standings",
        lambda year, view=None, *_, **__: (
            f"standings:{year}:{str(view) if view else 'division'}"
        ),
    )(func)


def cached_team_info(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache team info API calls.
    
    5-minute TTL since team info with standings rarely changes mid-game.
    """
    return _cached(
        "teams", lambda team_id, season=None, *_, **__: f"team_info:{team_id}:{season}"
    )(func)


def cached_team_detail(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache team detail API calls.
    
    5-minute TTL since team details (venue, league, division) rarely change.
    """
    return _cached("teams", lambda team_id, *_, **__: f"team_detail:{team_id}")(func)


def cached_league_rates(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache league-wide batting rates.

    These are aggregated from all 30 clubs, so they move by ten-thousandths
    over a full day. Sharing the 5-minute team TTL is conservative.
    """
    return _cached("teams", lambda season, *_, **__: f"league_rates:{season}")(func)


def cached_team_leaders(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache team leader boards.

    Season totals, so they move once a day at most. Shares the 5-minute
    team TTL rather than introducing a longer one of its own — the win is
    collapsing the burst of requests a single page makes, not holding the
    figures for hours.
    """
    return _cached(
        "teams", lambda team_id, season, *_, **__: f"team_leaders:{team_id}:{season}"
    )(func)


def cached_team_schedule(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache team schedule API calls.
    
    2-minute TTL since schedules can update for postponements/changes.
    """
    return _cached(
        "teams",
        lambda team_id, *args, **kwargs: (
            f"team_schedule:{team_id}:{_make_cache_key(*args, **kwargs)}"
        ),
    )(func)


def cached_team_roster(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache team roster API calls.
    
    5-minute TTL since rosters don't change frequently.
    """
    return _cached(
        "teams",
        lambda team_id, *args, **kwargs: (
            f"team_roster:{team_id}:{_make_cache_key(*args, **kwargs)}"
        ),
    )(func)


def cached_team_coaches(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache team coaches API calls.
    
    5-minute TTL since coaching staff rarely changes.
    """
    return _cached("teams", lambda team_id, *_, **__: f"team_coaches:{team_id}")(func)


def cached_matchup_analysis(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache AI-generated matchup analyses.
    
    30-minute TTL since AI analyses are expensive and player stats
    don't change within a game.
    """
    return _cached(
        "matchup",
        lambda batter_id, pitcher_id, season, *_, **__: (
            f"matchup:{batter_id}:{pitcher_id}:{season}"
        ),
    )(func)


# ----------------------------------------------------------------------------
# Preview lookups that previously bypassed the cache
# ----------------------------------------------------------------------------

def cached_head_to_head_schedule(func: Callable[..., T]) -> Callable[..., T]:
    """Season series between two clubs; it changes only when a meeting ends."""
    return _cached(
        "teams",
        lambda team_id, opponent_id, season, time_zone="America/New_York", *_, **__: (
            f"h2h_schedule:{team_id}:{opponent_id}:{season}:{time_zone}"
        ),
    )(func)


def cached_pitcher_game_logs(func: Callable[..., T]) -> Callable[..., T]:
    """
    Game logs for a set of pitchers.
    
    Ids are sorted for the key because callers build the list from a set, and
    consumers index the response by pitcher id rather than by position.
    """
    return _cached(
        "gamelogs",
        lambda pitcher_ids, season, game_type="R", *_, **__: (
            f"pitcher_gamelogs:{','.join(map(str, sorted(pitcher_ids)))}:{season}:{game_type}"
        ),
    )(func)


def cached_game_schedule(func: Callable[..., T]) -> Callable[..., T]:
    """One game's schedule entry; probable pitchers and lineups post hours before first pitch."""
    return _cached("schedule", lambda game_pk, *_, **__: f"game_schedule:{game_pk}")(func)


def cached_team_season_schedule(func: Callable[..., T]) -> Callable[..., T]:
    """A club's whole-season schedule, used to find its most recent completed game."""
    return _cached(
        "schedule", lambda team_id, season, *_, **__: f"team_season_schedule:{team_id}:{season}"
    )(func)


def cached_final_boxscore(func: Callable[..., T]) -> Callable[..., T]:
    """Boxscore of a completed game; callers must only pass games that are Final."""
    return _cached("final_boxscore", lambda game_pk, *_, **__: f"final_boxscore:{game_pk}")(func)


def cached_league_standings(func: Callable[..., T]) -> Callable[..., T]:
    """League-wide regular-season standings from the Stats API (not the BDF view)."""
    return _cached("standings", lambda season, *_, **__: f"league_standings:{season}")(func)


# ============================================================================
# Cache Management
# ============================================================================

def clear_game_cache(game_id: Optional[int] = None) -> int:
    """
    Clear cached data for a specific game or all games.
    
    Args:
        game_id: Specific game to clear, or None to clear all
    
    Returns:
        Number of cache entries cleared
    """
    cleared = 0
    
    if game_id is None:
        # Clear all game caches
        cleared += len(_game_feed_cache)
        cleared += len(_game_feed_bytes_cache)
        cleared += len(_game_content_cache)
        _game_feed_cache.clear()
        _game_feed_bytes_cache.clear()
        _game_content_cache.clear()
    else:
        # Clear specific game
        feed_key = f"feed:{game_id}"
        feed_bytes_key = f"feed_bytes:{game_id}"
        content_key = f"content:{game_id}"
        
        if feed_key in _game_feed_cache:
            del _game_feed_cache[feed_key]
            cleared += 1
        if feed_bytes_key in _game_feed_bytes_cache:
            del _game_feed_bytes_cache[feed_bytes_key]
            cleared += 1
        if content_key in _game_content_cache:
            del _game_content_cache[content_key]
            cleared += 1
    
    return cleared


def clear_schedule_cache() -> int:
    """Clear all cached schedule data."""
    cleared = len(_schedule_cache)
    _schedule_cache.clear()
    return cleared


def clear_player_cache(player_id: Optional[int] = None) -> int:
    """
    Clear cached player data.
    
    Args:
        player_id: Specific player to clear, or None to clear all
    
    Returns:
        Number of cache entries cleared
    """
    if player_id is None:
        cleared = len(_player_cache)
        _player_cache.clear()
        return cleared
    
    # Clear entries matching this player_id
    cleared = 0
    keys_to_delete = [
        k for k in _player_cache.keys()
        if k.startswith(f"player:{player_id}") or
           k.startswith(f"player_stats:{player_id}:") or
           k.startswith(f"player_profile:{player_id}") or
           k.startswith(f"hot_cold_zones:{player_id}:")
    ]
    for key in keys_to_delete:
        del _player_cache[key]
        cleared += 1
    
    return cleared


def clear_teams_cache(team_id: Optional[int] = None) -> int:
    """
    Clear cached team data.
    
    Args:
        team_id: Specific team to clear, or None to clear all
    
    Returns:
        Number of cache entries cleared
    """
    if team_id is None:
        cleared = len(_teams_cache)
        _teams_cache.clear()
        return cleared
    
    # Clear entries matching this team_id
    cleared = 0
    keys_to_delete = [
        k for k in _teams_cache.keys()
        if k.startswith(f"team_info:{team_id}:") or
           k.startswith(f"team_schedule:{team_id}:")
    ]
    for key in keys_to_delete:
        del _teams_cache[key]
        cleared += 1
    
    return cleared


def clear_matchup_cache(
    batter_id: Optional[int] = None,
    pitcher_id: Optional[int] = None,
) -> int:
    """
    Clear cached matchup analyses.
    
    Args:
        batter_id: Clear matchups involving this batter, or None
        pitcher_id: Clear matchups involving this pitcher, or None
        If both are None, clears all matchup cache.
    
    Returns:
        Number of cache entries cleared
    """
    if batter_id is None and pitcher_id is None:
        cleared = len(_matchup_cache)
        _matchup_cache.clear()
        return cleared
    
    # Clear entries matching the specified player(s)
    cleared = 0
    keys_to_delete = []
    
    for key in _matchup_cache.keys():
        # Key format: matchup:{batter_id}:{pitcher_id}:{season}
        parts = key.split(":")
        if len(parts) >= 3:
            key_batter = int(parts[1])
            key_pitcher = int(parts[2])
            
            if batter_id and key_batter == batter_id:
                keys_to_delete.append(key)
            elif pitcher_id and key_pitcher == pitcher_id:
                keys_to_delete.append(key)
    
    for key in keys_to_delete:
        del _matchup_cache[key]
        cleared += 1
    
    return cleared


def clear_gamelogs_cache(player_id: Optional[int] = None) -> int:
    """
    Clear cached player game logs.
    
    Args:
        player_id: Specific player to clear, or None to clear all
    
    Returns:
        Number of cache entries cleared
    """
    if player_id is None:
        cleared = len(_gamelogs_cache)
        _gamelogs_cache.clear()
        return cleared
    
    # Clear entries matching this player_id
    cleared = 0
    keys_to_delete = [
        k for k in _gamelogs_cache.keys()
        if k.startswith(f"gamelogs:{player_id}:")
    ]
    for key in keys_to_delete:
        del _gamelogs_cache[key]
        cleared += 1
    
    return cleared


def get_cache_stats() -> dict[str, Any]:
    """
    Size, limits, and hit/miss counters for every cache.

    Counts only: no keys or cached values, so it is safe to expose for
    monitoring. `hit_rate` is hits over all lookups; `coalesced` lookups also
    avoided an upstream call by joining one already in flight.
    """
    stats: dict[str, Any] = {}
    for name, cache in _REGIONS.items():
        counters = _counters[name]
        lookups = counters.hits + counters.misses + counters.coalesced
        stats[name] = {
            "size": len(cache),
            "maxsize": cache.maxsize,
            "ttl": cache.ttl,
            **asdict(counters),
            "hit_rate": round(counters.hits / lookups, 3) if lookups else None,
        }
    return stats


def reset_cache_counters() -> None:
    """Zero the hit/miss counters (tests and manual before/after measurements)."""
    for name in _counters:
        _counters[name] = _Counters()
