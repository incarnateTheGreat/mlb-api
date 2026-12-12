"""Independent bounded source requests and successful-only normalized caching."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from json import JSONDecodeError
from typing import Any, Protocol

import httpx

from app.models.postseason import PostseasonBracket

from .cache import PostseasonCache
from .normalize import add_qualifiers, empty_bracket, normalize_postseason, utc_now
from .parsing import InvalidPostseasonPayload, record
from .seeds import add_postseason_seeds

logger = logging.getLogger(__name__)
UPSTREAM_TIMEOUT_SECONDS = 12.0
RESULTS_UNAVAILABLE = "Postseason results are temporarily unavailable. Please try refreshing."
QUALIFICATION_UNAVAILABLE = "Qualification information is temporarily unavailable; available series are still shown."


class PostseasonClient(Protocol):
    async def get_postseason_series(self, year: int) -> Any: ...

    async def get_regular_season_standings(self, year: int) -> Any: ...


@dataclass(frozen=True)
class SourceResult:
    payload: Any = None
    failed: bool = False


async def _fetch(operation: Callable[[], Awaitable[Any]], field: str, year: int) -> SourceResult:
    try:
        async with asyncio.timeout(UPSTREAM_TIMEOUT_SECONDS):
            payload = await operation()
            if not isinstance(record(payload).get(field), list):
                raise InvalidPostseasonPayload(f"Missing {field} array")
            return SourceResult(payload=payload)
    except (httpx.HTTPError, TimeoutError, JSONDecodeError, UnicodeDecodeError, InvalidPostseasonPayload) as exc:
        # Exception text may contain URLs or upstream bodies; log only safe categories.
        logger.warning("Postseason %s source failed for %s (%s)", field, year, type(exc).__name__)
        return SourceResult(failed=True)


class PostseasonService:
    def __init__(self, *, clock: Callable[[], datetime] = utc_now, cache: PostseasonCache | None = None) -> None:
        self.clock = clock
        self.cache = cache if cache is not None else PostseasonCache()

    async def get_postseason(self, year: int, client: PostseasonClient) -> PostseasonBracket:
        now = self.clock().astimezone(timezone.utc)
        bracket = empty_bracket(year, now)
        if bracket.state == "none":
            return bracket
        current = year == now.year
        cached = self.cache.get(year, current)
        if cached is not None:
            return cached
        # TaskGroup cancels and awaits siblings if the caller cancels or a programming
        # error occurs. Expected source failures are captured separately by _fetch.
        standings_task = None
        async with asyncio.TaskGroup() as group:
            series_task = group.create_task(_fetch(lambda: client.get_postseason_series(year), "series", year))
            if current or year >= 1998:
                standings_task = group.create_task(_fetch(lambda: client.get_regular_season_standings(year), "records", year))
        series = series_task.result()
        standings = standings_task.result() if standings_task else SourceResult()
        if series.failed:
            bracket.state = "unavailable"
            bracket.notices.append(RESULTS_UNAVAILABLE)
        else:
            # Parsing/model bugs must surface, not become a plausible empty bracket.
            bracket = normalize_postseason(year, series.payload, now)
        if not standings.failed:
            add_postseason_seeds(bracket, standings.payload)
        if current:
            if standings.failed:
                if bracket.champion is None:
                    bracket.notices.append(QUALIFICATION_UNAVAILABLE)
                    if bracket.state != "unavailable":
                        bracket.state = "partial"
            else:
                add_qualifiers(bracket, standings.payload)
        # Validate after mutations and before storing. Validation errors are not caught.
        bracket = PostseasonBracket.model_validate(bracket.model_dump())
        cacheable = bracket.state == "ready" or (current and bracket.state == "pending")
        if cacheable and not series.failed and not standings.failed:
            self.cache.put(bracket, current)
        return bracket


_service = PostseasonService()


def get_postseason_service() -> PostseasonService:
    return _service
