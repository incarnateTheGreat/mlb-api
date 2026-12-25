"""
In-memory caching for MLB API responses.

Uses cachetools TTLCache for fast, automatic expiration.
This avoids the extra network hop penalty when proxying MLB API calls.

Key differences from the Postgres cache:
- In-memory: Much faster (nanoseconds vs milliseconds)
- Not persistent: Lost on restart
- Per-instance: Not shared across workers

Use this for:
- High-frequency read-only data (game feeds during live games)
- Data that changes frequently (live scores every 10s)
- Reducing MLB API rate limit pressure

Use Postgres cache (CacheService) for:
- Expensive-to-compute data (AI summaries)
- Data that should survive restarts
- Shared state across multiple workers
"""

import hashlib
import json
from functools import wraps
from typing import Any, Callable, Optional, TypeVar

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

# Division race cache: 15 min TTL, max 30 entries (6 divisions x a few seasons)
# A season-long race gains at most one point per day, and building it costs
# a full-season schedule request
_division_race_cache: TTLCache = TTLCache(maxsize=30, ttl=900)

# Win probability, live games: 15 second TTL
# MLB recomputes it once per completed plate appearance, so this keeps a live
# chart within one play of the game while capping upstream calls at four a
# minute per game, however many people are watching.
_win_probability_live_cache: TTLCache = TTLCache(maxsize=200, ttl=15)

# Win probability, final games: 6 hour TTL
# A final game never changes again; the TTL only bounds memory.
_win_probability_final_cache: TTLCache = TTLCache(maxsize=500, ttl=6 * 60 * 60)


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


def cached_game_feed(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache game feed API calls.
    
    Short 10-second TTL for live game data that updates frequently.
    """
    @wraps(func)
    async def wrapper(self, game_id: int, *args, **kwargs) -> T:
        cache_key = f"feed:{game_id}"
        
        # Check cache
        if cache_key in _game_feed_cache:
            return _game_feed_cache[cache_key]
        
        # Fetch from API
        result = await func(self, game_id, *args, **kwargs)
        
        # Store in cache
        _game_feed_cache[cache_key] = result
        return result
    
    return wrapper


def cached_game_feed_bytes(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache game feed as pre-serialized JSON bytes.
    
    Returns (bytes, dict) tuple - bytes for fast HTTP response,
    dict for any processing that needs the parsed data.
    
    This avoids re-serializing multi-MB payloads on every request,
    which is the main bottleneck for live game feed endpoints.
    """
    @wraps(func)
    async def wrapper(self, game_id: int, *args, **kwargs) -> tuple[bytes, dict]:
        cache_key = f"feed_bytes:{game_id}"
        
        # Check cache
        if cache_key in _game_feed_bytes_cache:
            return _game_feed_bytes_cache[cache_key]
        
        # Fetch from API
        result = await func(self, game_id, *args, **kwargs)
        
        # Serialize once with orjson (10x faster than stdlib json)
        json_bytes = orjson.dumps(result)
        cached_value = (json_bytes, result)
        
        # Store in cache
        _game_feed_bytes_cache[cache_key] = cached_value
        return cached_value
    
    return wrapper


def get_cached_game_feed_bytes(game_id: int) -> Optional[bytes]:
    """
    Get pre-serialized game feed JSON bytes from cache.
    
    Returns None if not cached. Use this in endpoints to return
    cached bytes directly without re-serialization.
    """
    cache_key = f"feed_bytes:{game_id}"
    if cache_key in _game_feed_bytes_cache:
        json_bytes, _ = _game_feed_bytes_cache[cache_key]
        return json_bytes
    return None


def cache_game_feed_bytes(game_id: int, data: dict) -> bytes:
    """
    Cache game feed data and return serialized JSON bytes.
    
    Use this to serialize once and cache both the bytes and dict.
    """
    cache_key = f"feed_bytes:{game_id}"
    json_bytes = orjson.dumps(data)
    _game_feed_bytes_cache[cache_key] = (json_bytes, data)
    return json_bytes


def cached_game_content(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache game content (videos/articles) API calls.
    
    5-minute TTL since highlights don't change as frequently.
    """
    @wraps(func)
    async def wrapper(self, game_id: int, *args, **kwargs) -> T:
        cache_key = f"content:{game_id}"
        
        # Check cache
        if cache_key in _game_content_cache:
            return _game_content_cache[cache_key]
        
        # Fetch from API
        result = await func(self, game_id, *args, **kwargs)
        
        # Store in cache
        _game_content_cache[cache_key] = result
        return result
    
    return wrapper


def cached_schedule(ttl_override: Optional[int] = None):
    """
    Decorator to cache schedule API calls.
    
    Args:
        ttl_override: Optional TTL in seconds (uses default 30s if not provided)
    """
    def decorator(func: Callable[..., T]) -> Callable[..., T]:
        @wraps(func)
        async def wrapper(self, *args, **kwargs) -> T:
            cache_key = f"schedule:{_make_cache_key(*args, **kwargs)}"
            
            # Check cache
            if cache_key in _schedule_cache:
                return _schedule_cache[cache_key]
            
            # Fetch from API
            result = await func(self, *args, **kwargs)
            
            # Store in cache
            _schedule_cache[cache_key] = result
            return result
        
        return wrapper
    return decorator


def cached_player(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache player bio API calls.
    
    10-minute TTL since player bios rarely change.
    """
    @wraps(func)
    async def wrapper(self, player_id: int, *args, **kwargs) -> T:
        cache_key = f"player:{player_id}"
        
        if cache_key in _player_cache:
            return _player_cache[cache_key]
        
        result = await func(self, player_id, *args, **kwargs)
        _player_cache[cache_key] = result
        return result
    
    return wrapper


def cached_player_stats(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache player stats API calls.
    
    Includes season in cache key since stats differ by year.
    """
    @wraps(func)
    async def wrapper(self, player_id: int, season: int, *args, **kwargs) -> T:
        cache_key = f"player_stats:{player_id}:{season}:{_make_cache_key(*args, **kwargs)}"
        
        if cache_key in _player_cache:
            return _player_cache[cache_key]
        
        result = await func(self, player_id, season, *args, **kwargs)
        _player_cache[cache_key] = result
        return result
    
    return wrapper


def cached_batter_vs_pitcher(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache career batter-vs-pitcher splits.

    Career head-to-head totals only move when the two players actually
    face each other, so the 10-minute player TTL is generous here.
    """
    @wraps(func)
    async def wrapper(self, batter_id: int, pitcher_id: int, *args, **kwargs) -> T:
        cache_key = f"h2h:{batter_id}:{pitcher_id}"

        if cache_key in _player_cache:
            return _player_cache[cache_key]

        result = await func(self, batter_id, pitcher_id, *args, **kwargs)
        _player_cache[cache_key] = result
        return result

    return wrapper


def cached_platoon_splits(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache vs-LHP/vs-RHP platoon splits.

    Season-long splits barely move game to game, so these share the
    10-minute player cache.
    """
    @wraps(func)
    async def wrapper(self, player_id: int, season: int, group: str = "hitting", *args, **kwargs) -> T:
        cache_key = f"platoon:{player_id}:{season}:{group}"

        if cache_key in _player_cache:
            return _player_cache[cache_key]

        result = await func(self, player_id, season, group, *args, **kwargs)
        _player_cache[cache_key] = result
        return result

    return wrapper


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
    @wraps(func)
    async def wrapper(self, player_id: int, *args, **kwargs) -> T:
        cache_key = f"player_profile:{player_id}"
        
        if cache_key in _player_cache:
            return _player_cache[cache_key]
        
        result = await func(self, player_id, *args, **kwargs)
        _player_cache[cache_key] = result
        return result
    
    return wrapper


def cached_player_gamelogs(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache player game logs API calls.
    
    2-minute TTL because gamelogs include live game data that updates
    during games. Cache key includes player_id, season, month, and game_type.
    """
    @wraps(func)
    async def wrapper(
        self,
        player_id: int,
        season: int,
        month: Optional[int] = None,
        game_type: str = "R",
        *args,
        **kwargs,
    ) -> T:
        cache_key = f"gamelogs:{player_id}:{season}:{month}:{game_type}"
        
        if cache_key in _gamelogs_cache:
            return _gamelogs_cache[cache_key]
        
        result = await func(self, player_id, season, month, game_type, *args, **kwargs)
        _gamelogs_cache[cache_key] = result
        return result
    
    return wrapper


def cached_standings(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache standings API calls.
    
    5-minute TTL since standings only change after games complete.
    Cache key includes both year and view to handle different standings types.
    """
    @wraps(func)
    async def wrapper(self, year: int, view: Any = None, *args, **kwargs) -> T:
        # Get view value - could be positional or keyword arg
        view_key = str(view) if view else "division"
        cache_key = f"standings:{year}:{view_key}"
        
        if cache_key in _standings_cache:
            return _standings_cache[cache_key]
        
        result = await func(self, year, view, *args, **kwargs)
        _standings_cache[cache_key] = result
        return result
    
    return wrapper


def cached_division_race(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache a built division race per season and division.

    A None result (unknown division) is not cached, so a transient upstream
    gap does not stick for the full TTL.
    """
    @wraps(func)
    async def wrapper(client: Any, year: int, division_id: int) -> T:
        cache_key = f"division_race:{year}:{division_id}"

        if cache_key in _division_race_cache:
            return _division_race_cache[cache_key]

        result = await func(client, year, division_id)

        if result is not None:
            _division_race_cache[cache_key] = result

        return result

    return wrapper


def cached_team_info(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache team info API calls.
    
    5-minute TTL since team info with standings rarely changes mid-game.
    """
    @wraps(func)
    async def wrapper(self, team_id: int, season: Optional[int] = None, *args, **kwargs) -> T:
        cache_key = f"team_info:{team_id}:{season}"
        
        if cache_key in _teams_cache:
            return _teams_cache[cache_key]
        
        result = await func(self, team_id, season, *args, **kwargs)
        _teams_cache[cache_key] = result
        return result
    
    return wrapper


def cached_team_detail(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache team detail API calls.
    
    5-minute TTL since team details (venue, league, division) rarely change.
    """
    @wraps(func)
    async def wrapper(self, team_id: int, *args, **kwargs) -> T:
        cache_key = f"team_detail:{team_id}"
        
        if cache_key in _teams_cache:
            return _teams_cache[cache_key]
        
        result = await func(self, team_id, *args, **kwargs)
        _teams_cache[cache_key] = result
        return result
    
    return wrapper


def cached_league_rates(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache league-wide batting rates.

    These are aggregated from all 30 clubs, so they move by ten-thousandths
    over a full day. Sharing the 5-minute team TTL is conservative.
    """
    @wraps(func)
    async def wrapper(self, season: int, *args, **kwargs) -> T:
        cache_key = f"league_rates:{season}"

        if cache_key in _teams_cache:
            return _teams_cache[cache_key]

        result = await func(self, season, *args, **kwargs)
        _teams_cache[cache_key] = result
        return result

    return wrapper


def cached_team_leaders(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache team leader boards.

    Season totals, so they move once a day at most. Shares the 5-minute
    team TTL rather than introducing a longer one of its own — the win is
    collapsing the burst of requests a single page makes, not holding the
    figures for hours.
    """
    @wraps(func)
    async def wrapper(self, team_id: int, season: int, *args, **kwargs) -> T:
        cache_key = f"team_leaders:{team_id}:{season}"

        if cache_key in _teams_cache:
            return _teams_cache[cache_key]

        result = await func(self, team_id, season, *args, **kwargs)
        _teams_cache[cache_key] = result
        return result

    return wrapper


def cached_team_schedule(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache team schedule API calls.
    
    2-minute TTL since schedules can update for postponements/changes.
    """
    @wraps(func)
    async def wrapper(self, team_id: int, *args, **kwargs) -> T:
        cache_key = f"team_schedule:{team_id}:{_make_cache_key(*args, **kwargs)}"
        
        if cache_key in _teams_cache:
            return _teams_cache[cache_key]
        
        result = await func(self, team_id, *args, **kwargs)
        _teams_cache[cache_key] = result
        return result
    
    return wrapper


def cached_team_roster(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache team roster API calls.
    
    5-minute TTL since rosters don't change frequently.
    """
    @wraps(func)
    async def wrapper(self, team_id: int, *args, **kwargs) -> T:
        cache_key = f"team_roster:{team_id}:{_make_cache_key(*args, **kwargs)}"
        
        if cache_key in _teams_cache:
            return _teams_cache[cache_key]
        
        result = await func(self, team_id, *args, **kwargs)
        _teams_cache[cache_key] = result
        return result
    
    return wrapper


def cached_team_coaches(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache team coaches API calls.
    
    5-minute TTL since coaching staff rarely changes.
    """
    @wraps(func)
    async def wrapper(self, team_id: int, *args, **kwargs) -> T:
        cache_key = f"team_coaches:{team_id}"
        
        if cache_key in _teams_cache:
            return _teams_cache[cache_key]
        
        result = await func(self, team_id, *args, **kwargs)
        _teams_cache[cache_key] = result
        return result
    
    return wrapper


def cached_matchup_analysis(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator to cache AI-generated matchup analyses.
    
    30-minute TTL since AI analyses are expensive and player stats
    don't change within a game.
    """
    @wraps(func)
    async def wrapper(self, batter_id: int, pitcher_id: int, season: int, *args, **kwargs) -> T:
        cache_key = f"matchup:{batter_id}:{pitcher_id}:{season}"
        
        if cache_key in _matchup_cache:
            return _matchup_cache[cache_key]
        
        result = await func(self, batter_id, pitcher_id, season, *args, **kwargs)
        _matchup_cache[cache_key] = result
        return result
    
    return wrapper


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
    
    for key in keys_to_delete:
        del _matchup_cache[key]
        cleared += 1
    
    return cleared


def get_cached_win_probability(game_id: int) -> Optional[dict[str, Any]]:
    """A game's shaped win probability, from whichever tier holds it."""
    final = _win_probability_final_cache.get(game_id)

    if final is not None:
        return final

    return _win_probability_live_cache.get(game_id)


def cache_win_probability(
    game_id: int, value: dict[str, Any], *, final: bool
) -> None:
    """Store a final game for hours and a live one for a single play."""
    if final:
        _win_probability_live_cache.pop(game_id, None)
        _win_probability_final_cache[game_id] = value
    else:
        _win_probability_live_cache[game_id] = value


def clear_win_probability_cache() -> int:
    """Drop every cached win probability. Returns the number removed."""
    cleared = len(_win_probability_live_cache) + len(_win_probability_final_cache)
    _win_probability_live_cache.clear()
    _win_probability_final_cache.clear()

    return cleared


def get_cache_stats() -> dict[str, Any]:
    """
    Get cache statistics for monitoring.
    
    Returns dict with cache sizes and max sizes.
    """
    return {
        "game_feed": {
            "size": len(_game_feed_cache),
            "maxsize": _game_feed_cache.maxsize,
            "ttl": _game_feed_cache.ttl,
        },
        "game_feed_bytes": {
            "size": len(_game_feed_bytes_cache),
            "maxsize": _game_feed_bytes_cache.maxsize,
            "ttl": _game_feed_bytes_cache.ttl,
        },
        "game_content": {
            "size": len(_game_content_cache),
            "maxsize": _game_content_cache.maxsize,
            "ttl": _game_content_cache.ttl,
        },
        "schedule": {
            "size": len(_schedule_cache),
            "maxsize": _schedule_cache.maxsize,
            "ttl": _schedule_cache.ttl,
        },
        "player": {
            "size": len(_player_cache),
            "maxsize": _player_cache.maxsize,
            "ttl": _player_cache.ttl,
        },
        "teams": {
            "size": len(_teams_cache),
            "maxsize": _teams_cache.maxsize,
            "ttl": _teams_cache.ttl,
        },
        "matchup": {
            "size": len(_matchup_cache),
            "maxsize": _matchup_cache.maxsize,
            "ttl": _matchup_cache.ttl,
        },
        "gamelogs": {
            "size": len(_gamelogs_cache),
            "maxsize": _gamelogs_cache.maxsize,
            "ttl": _gamelogs_cache.ttl,
        },
        "win_probability_live": {
            "size": len(_win_probability_live_cache),
            "maxsize": _win_probability_live_cache.maxsize,
            "ttl": _win_probability_live_cache.ttl,
        },
        "win_probability_final": {
            "size": len(_win_probability_final_cache),
            "maxsize": _win_probability_final_cache.maxsize,
            "ttl": _win_probability_final_cache.ttl,
        },
    }
