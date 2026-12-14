"""Bounded per-worker successful-result caches, isolated from caller mutations."""

from collections.abc import Callable
from time import monotonic

from cachetools import TTLCache

from app.models.postseason import PostseasonBracket


class PostseasonCache:
    def __init__(self, timer: Callable[[], float] = monotonic, maxsize: int = 256) -> None:
        self.current: TTLCache = TTLCache(maxsize=maxsize, ttl=30, timer=timer)
        self.historical: TTLCache = TTLCache(maxsize=maxsize, ttl=24 * 60 * 60, timer=timer)

    def get(self, year: int, current: bool) -> PostseasonBracket | None:
        bucket = self.current if current else self.historical
        cached = bucket.get((1, year))
        return cached.model_copy(deep=True) if cached is not None else None

    def put(self, bracket: PostseasonBracket, current: bool) -> None:
        bucket = self.current if current else self.historical
        bucket[(bracket.schema_version, bracket.year)] = bracket.model_copy(deep=True)

    def clear(self) -> None:
        self.current.clear()
        self.historical.clear()
