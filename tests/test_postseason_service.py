import asyncio
from datetime import timedelta
from json import JSONDecodeError

import httpx
import pytest
from pydantic import ValidationError

from app.services.postseason import service as service_module
from app.services.postseason.cache import PostseasonCache
from app.services.postseason.service import (
    QUALIFICATION_UNAVAILABLE,
    RESULTS_UNAVAILABLE,
    PostseasonService,
)
from tests.postseason_helpers import NOW, FakeClient, completed_payload, world_payload


@pytest.mark.parametrize("year", [1904, 1994])
async def test_unplayed_seasons_make_no_source_calls(year):
    client = FakeClient()
    bracket = await PostseasonService(clock=lambda: NOW).get_postseason(year, client)
    assert bracket.state == "none"
    assert not client.calls


@pytest.mark.parametrize("year", [1903, 1968, 1981, 1997, 1998, 2000, 2026])
async def test_standings_fetch_cutoff(year):
    client = FakeClient()
    await PostseasonService(clock=lambda: NOW).get_postseason(year, client)
    assert ("series", year) in client.calls
    assert (("standings", year) in client.calls) == (year >= 1998)


@pytest.mark.parametrize(("series_failed", "standings_failed", "state", "notices"), [
    (False, False, "pending", []),
    (True, False, "unavailable", [RESULTS_UNAVAILABLE]),
    (False, True, "partial", [QUALIFICATION_UNAVAILABLE]),
    (True, True, "unavailable", [RESULTS_UNAVAILABLE, QUALIFICATION_UNAVAILABLE]),
])
async def test_independent_failure_matrix(series_failed, standings_failed, state, notices):
    failure = httpx.ConnectError("private upstream URL must never be returned")
    standings = {"records": [{"league": {"id": 103}, "teamRecords": [
        {"team": {"id": 1, "name": "Qualified"}, "clinched": True},
    ]}]}
    client = FakeClient(series=failure if series_failed else {"series": []},
                        standings=failure if standings_failed else standings)
    service = PostseasonService(clock=lambda: NOW)
    bracket = await service.get_postseason(2026, client)
    assert bracket.state == state and bracket.notices == notices
    assert bool(bracket.qualifiers) == (not standings_failed)
    assert len(client.calls) == 2
    if series_failed or standings_failed:
        assert len(service.cache.current) == 0


async def test_optional_standings_failure_preserves_historical_games_and_does_not_cache():
    service = PostseasonService(clock=lambda: NOW)
    client = FakeClient(completed_payload(), httpx.ReadTimeout("timeout"))
    bracket = await service.get_postseason(2000, client)
    assert bracket.state == "ready" and bracket.champion is not None
    assert bracket.notices == []
    assert all(team.seed is None for series in bracket.series for team in series.teams)
    await service.get_postseason(2000, client)
    assert len(client.calls) == 4
    client.standings = {"records": []}
    await service.get_postseason(2000, client)
    await service.get_postseason(2000, client)
    assert len(client.calls) == 6


async def test_current_champion_suppresses_qualification_notice_but_failure_not_cached():
    service = PostseasonService(clock=lambda: NOW)
    client = FakeClient(completed_payload(2026), httpx.ConnectError("no standings"))
    bracket = await service.get_postseason(2026, client)
    assert bracket.state == "ready" and bracket.champion is not None
    assert not bracket.notices
    assert not service.cache.current


@pytest.mark.parametrize("payload", [[], {}, {"series": {}}, "bad", JSONDecodeError("invalid", "x", 0), UnicodeDecodeError("utf8", b"\xff", 0, 1, "invalid")])
async def test_malformed_series_source_is_unavailable(payload):
    bracket = await PostseasonService(clock=lambda: NOW).get_postseason(2026, FakeClient(series=payload))
    assert bracket.state == "unavailable" and bracket.notices == [RESULTS_UNAVAILABLE]


@pytest.mark.parametrize("payload", [[], {}, {"records": {}}, "bad", JSONDecodeError("invalid", "x", 0)])
async def test_malformed_standings_source_is_not_cached(payload):
    service = PostseasonService(clock=lambda: NOW)
    current = await service.get_postseason(2026, FakeClient(standings=payload))
    assert current.state == "partial" and current.notices == [QUALIFICATION_UNAVAILABLE]
    historical = await service.get_postseason(2000, FakeClient(completed_payload(), payload))
    assert historical.state == "ready" and historical.notices == []
    assert not service.cache.current and not service.cache.historical


async def test_requests_start_concurrently():
    series_started, standings_started = asyncio.Event(), asyncio.Event()

    class Client:
        async def get_postseason_series(self, year):
            series_started.set()
            await standings_started.wait()
            return {"series": []}

        async def get_regular_season_standings(self, year):
            standings_started.set()
            await series_started.wait()
            return {"records": []}

    async with asyncio.timeout(1):
        bracket = await PostseasonService(clock=lambda: NOW).get_postseason(2026, Client())
    assert bracket.state == "pending"


@pytest.mark.parametrize("slow_source", ["series", "standings"])
async def test_each_source_timeout_is_independent(monkeypatch, slow_source):
    assert service_module.UPSTREAM_TIMEOUT_SECONDS == 12
    monkeypatch.setattr(service_module, "UPSTREAM_TIMEOUT_SECONDS", 0.01)
    cancelled = asyncio.Event()

    async def hang():
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    class Client(FakeClient):
        async def get_postseason_series(self, year):
            if slow_source == "series":
                return await hang()
            return await super().get_postseason_series(year)

        async def get_regular_season_standings(self, year):
            if slow_source == "standings":
                return await hang()
            return {"records": [{"league": {"id": 103}, "teamRecords": [
                {"team": {"id": 1, "name": "Qualified"}, "clinched": True},
            ]}]}

    bracket = await PostseasonService(clock=lambda: NOW).get_postseason(2026, Client())
    assert cancelled.is_set()
    if slow_source == "series":
        assert bracket.state == "unavailable" and len(bracket.qualifiers) == 1
    else:
        assert bracket.state == "partial" and bracket.notices == [QUALIFICATION_UNAVAILABLE]


async def test_caller_cancellation_propagates_and_cleans_up_both_sources():
    started = {"series": asyncio.Event(), "standings": asyncio.Event()}
    cancelled = set()

    async def block(source):
        started[source].set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.add(source)

    class Client:
        async def get_postseason_series(self, year):
            return await block("series")

        async def get_regular_season_standings(self, year):
            return await block("standings")

    service = PostseasonService(clock=lambda: NOW)
    task = asyncio.create_task(service.get_postseason(2026, Client()))
    async with asyncio.timeout(1):
        await asyncio.gather(*(event.wait() for event in started.values()))
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert cancelled == {"series", "standings"}
    assert not service.cache.current


async def test_programming_errors_not_disguised_as_upstream_failures():
    with pytest.raises(ExceptionGroup) as caught:
        await PostseasonService(clock=lambda: NOW).get_postseason(2026, FakeClient(series=RuntimeError("bug")))
    assert isinstance(caught.value.exceptions[0], RuntimeError)


async def test_response_validation_errors_propagate(monkeypatch):
    def corrupt(bracket, payload):
        bracket.year = 1

    monkeypatch.setattr(service_module, "add_postseason_seeds", corrupt)
    with pytest.raises(ValidationError):
        await PostseasonService(clock=lambda: NOW).get_postseason(2026, FakeClient())


async def test_logs_do_not_expose_exception_text(caplog):
    client = FakeClient(series=httpx.ConnectError("https://private.example/?token=SECRET"))
    # App lifespan tests configure non-propagating app logging earlier in the full
    # suite. Attach directly rather than relying on pytest's root logger handler.
    service_module.logger.addHandler(caplog.handler)
    try:
        await PostseasonService(clock=lambda: NOW).get_postseason(2026, client)
    finally:
        service_module.logger.removeHandler(caplog.handler)
    assert "ConnectError" in caplog.text
    assert "SECRET" not in caplog.text and "private.example" not in caplog.text


@pytest.mark.parametrize(("year", "ttl", "payload"), [(2026, 30, {"series": []}), (1968, 86400, world_payload())])
async def test_cache_expiry_isolation_and_stable_fetch_timestamp(year, ttl, payload):
    tick = [0.0]
    clock = [NOW]
    cache = PostseasonCache(timer=lambda: tick[0])
    service = PostseasonService(clock=lambda: clock[0], cache=cache)
    client = FakeClient(series=payload)
    first = await service.get_postseason(year, client)
    original = first.model_dump()
    first.notices.append("caller mutation")
    first.series[0].wins["99"] = 99
    if first.champion:
        first.champion.name = "mutated champion"
        first.series[0].games[0].home.name = "mutated home"
    calls = len(client.calls)
    tick[0] = ttl - 0.01
    clock[0] += timedelta(seconds=ttl)
    second = await service.get_postseason(year, client)
    assert second.model_dump() == original and len(client.calls) == calls
    tick[0] = ttl
    third = await service.get_postseason(year, client)
    assert third.fetched_at != original["fetched_at"]
    assert len(client.calls) == calls * 2


async def test_live_inning_refreshes_after_cache_expiry_and_clears_when_final():
    tick = [0.0]
    service = PostseasonService(clock=lambda: NOW, cache=PostseasonCache(timer=lambda: tick[0]))
    payload = world_payload(1)
    source = payload["series"][0]["games"][0]
    source.update(
        status={"abstractGameState": "Live", "detailedState": "In Progress"},
        linescore={"currentInning": 5, "inningState": "Top", "offense": {"first": {"id": 660271}}},
    )
    client = FakeClient(payload)

    first = await service.get_postseason(2026, client)

    assert first.series[-1].games[0].inning_label == "Top 5th"
    assert first.series[-1].games[0].bases.first is True
    assert first.has_live_games

    source["linescore"]["inningState"] = "Bottom"
    source["linescore"]["offense"] = {"batter": {"id": 605141}}
    cached = await service.get_postseason(2026, client)

    assert cached.series[-1].games[0].inning_label == "Top 5th"
    assert cached.series[-1].games[0].bases.first is True
    assert len(client.calls) == 2

    tick[0] = 30
    refreshed = await service.get_postseason(2026, client)

    assert refreshed.series[-1].games[0].inning_label == "Bottom 5th"
    assert refreshed.series[-1].games[0].bases.model_dump() == {"first": False, "second": False, "third": False}
    assert len(client.calls) == 4

    source["status"] = {"abstractGameState": "Final", "detailedState": "Final"}
    tick[0] = 60
    final = await service.get_postseason(2026, client)

    assert final.series[-1].games[0].inning_label is None
    assert final.series[-1].games[0].bases is None
    assert not final.has_live_games
    assert len(client.calls) == 6


async def test_cache_current_ready_and_year_isolation():
    service = PostseasonService(clock=lambda: NOW)
    assert service.cache.current.maxsize == 256
    assert service.cache.historical.maxsize == 256
    client = FakeClient(completed_payload(2026))
    current = await service.get_postseason(2026, client)
    assert current.state == "ready"
    await service.get_postseason(2026, client)
    assert len(client.calls) == 2
    historical = await service.get_postseason(2025, client)
    assert historical.year == 2025 and len(client.calls) == 4


async def test_current_partial_from_successful_sources_not_cached():
    service = PostseasonService(clock=lambda: NOW)
    client = FakeClient({"series": [None]})
    first = await service.get_postseason(2026, client)
    await service.get_postseason(2026, client)
    assert first.state == "unavailable" and len(client.calls) == 4
    client.series = world_payload(5)  # Too many wins for best-of-seven.
    first = await service.get_postseason(2026, client)
    await service.get_postseason(2026, client)
    assert first.state == "partial" and len(client.calls) == 8
    assert not service.cache.current


async def test_cancelling_one_same_year_caller_does_not_cancel_another():
    service = PostseasonService(clock=lambda: NOW)
    started, release = asyncio.Event(), asyncio.Event()
    starts = 0

    class Client(FakeClient):
        async def get_postseason_series(self, year):
            nonlocal starts
            starts += 1
            if starts == 2:
                started.set()
            await release.wait()
            return {"series": []}

    first = asyncio.create_task(service.get_postseason(2026, Client()))
    second = asyncio.create_task(service.get_postseason(2026, Client()))
    try:
        async with asyncio.timeout(1):
            await started.wait()
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        release.set()
        assert (await second).state == "pending"
    finally:
        first.cancel()
        second.cancel()
        await asyncio.gather(first, second, return_exceptions=True)


@pytest.mark.parametrize("payload", [{"series": []}, world_payload(1), {"series": [None]}])
async def test_historical_degraded_results_not_cached(payload):
    service = PostseasonService(clock=lambda: NOW)
    client = FakeClient(payload)
    await service.get_postseason(1968, client)
    await service.get_postseason(1968, client)
    assert len(client.calls) == 2 and not service.cache.historical


async def test_cache_bounded_and_year_rollover_uses_historical_bucket():
    clock = [NOW]
    cache = PostseasonCache(maxsize=2)
    service = PostseasonService(clock=lambda: clock[0], cache=cache)
    client = FakeClient(world_payload())
    for year in (1966, 1967, 1968):
        await service.get_postseason(year, client)
    assert len(cache.historical) == 2 and (1, 1966) not in cache.historical
    assert cache.current.maxsize == 2
    client.series = {"series": []}
    await service.get_postseason(2026, client)
    clock[0] = NOW.replace(year=2027)
    result = await service.get_postseason(2026, client)
    assert result.state == "unavailable"
    assert (1, 2026) not in cache.historical
