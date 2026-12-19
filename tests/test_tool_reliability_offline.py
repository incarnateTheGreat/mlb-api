"""Real registry and tool wrappers, fake upstream client; never external calls."""

import asyncio
import json
import ssl
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app.services import tools
from app.services.tool_failures import tool_failure
from tests.test_copilot_service import offline_service
from tests.test_game_scoring_offline import GAME_ID, game_feed


@pytest.fixture
def registry(monkeypatch):
    service = offline_service(monkeypatch, copilot_tool_retries=2, copilot_tool_retry_backoff_ms=0)
    client = SimpleNamespace(get_game_feed_raw=AsyncMock(return_value=game_feed()),
                             get_player_stats=AsyncMock(return_value={"avg": ".300"}))
    monkeypatch.setattr(tools, "get_settings", lambda: service.settings)
    monkeypatch.setattr(tools, "get_mlb_client", lambda: client)
    return tools.ToolRegistry(), client


@pytest.mark.asyncio
async def test_real_tool_timeout_reaches_registry_retry(registry):
    registry, client = registry
    client.get_game_feed_raw.side_effect = [TimeoutError(), game_feed()]
    result = await registry.execute_tool("get_game_scoring", game_pk=GAME_ID)
    assert result["success"]
    assert result["retry_attempt"] == 2
    assert client.get_game_feed_raw.await_count == 2


@pytest.mark.asyncio
async def test_nested_cache_data_is_not_mutable_by_callers(registry):
    registry, client = registry
    first = await registry.execute_tool_cached("get_game_scoring", game_pk=GAME_ID)
    timestamp = first["data"]["fetched_at"]
    first["data"]["transitions"].clear()
    first["retry_failures"].append("caller mutation")
    second = await registry.execute_tool_cached("get_game_scoring", game_pk=GAME_ID)
    assert second["data"]["transitions"]
    assert second["retry_failures"] == []
    second["data"]["transitions"].clear()
    third = await registry.execute_tool_cached("get_game_scoring", game_pk=GAME_ID)
    assert third["data"]["transitions"]
    assert third["data"]["fetched_at"] == timestamp
    client.get_game_feed_raw.assert_awaited_once()


@pytest.mark.asyncio
async def test_legacy_tool_failure_does_not_expose_upstream_message(registry):
    registry, client = registry
    client.get_player_stats.side_effect = RuntimeError("private transport detail https://secret.invalid")
    result = await registry.execute_tool("get_player_stat_split", player_id=1, season=2024)
    assert not result["success"]
    assert "private transport detail" not in json.dumps(result)
    assert "secret.invalid" not in json.dumps(result)


def status_error(status, headers=None):
    response = httpx.Response(status, headers=headers, request=httpx.Request("GET", "https://private.invalid"))
    return httpx.HTTPStatusError("private upstream body", request=response.request, response=response)


@pytest.mark.parametrize("exc,retryable", [
    (TimeoutError(), True), (httpx.ReadTimeout("private"), True),
    (httpx.ConnectError("private"), True), (httpx.RemoteProtocolError("private"), True),
    (ValueError("timeout"), False), (RuntimeError("temporarily unavailable"), False),
    (status_error(400), False), (status_error(401), False), (status_error(403), False),
    (status_error(404), False), (status_error(408), True), (status_error(429), True),
    (status_error(500), True), (status_error(501), False), (status_error(502), True),
    (status_error(503), True), (status_error(504), True),
])
def test_classification_uses_types_and_status_not_exception_messages(exc, retryable):
    result = tool_failure(exc)
    assert result["retryable"] is retryable
    assert "private" not in json.dumps(result)


def test_certificate_failure_is_not_retried_or_weakened():
    exc = httpx.ConnectError("private TLS detail")
    exc.__cause__ = ssl.SSLCertVerificationError("private certificate")
    assert not tool_failure(exc)["retryable"]


@pytest.mark.parametrize("hint", ["60", "not-a-delay", "nan", "inf"])
def test_long_or_invalid_retry_after_stops_retries(hint):
    assert not tool_failure(status_error(429, {"Retry-After": hint}))["retryable"]


def test_http_date_retry_after_is_respected():
    later = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=4), usegmt=True)
    result = tool_failure(status_error(503, {"Retry-After": later}))
    assert result["retryable"]
    assert 2 <= result["retry_after_seconds"] <= 4


@pytest.mark.asyncio
@pytest.mark.parametrize("tool_name,kwargs,method", [
    ("get_game_scoring", {"game_pk": GAME_ID}, "get_game_feed_raw"),
    ("get_inning_recap", {"game_pk": GAME_ID, "inning": 1, "half": "top"}, "get_game_feed_raw"),
    ("get_player_stat_split", {"player_id": 1, "season": 2024}, "get_player_stats"),
    ("get_game_summary", {"game_pk": GAME_ID}, "get_game_boxscore"),
    ("get_team_schedule", {"team_id": 1, "start_date": "2024-01-01", "end_date": "2024-01-02"}, "get_schedule_range"),
])
async def test_bounded_retries_reach_actual_tool_wrappers(registry, tool_name, kwargs, method):
    registry, client = registry
    upstream = AsyncMock(side_effect=httpx.ReadTimeout("private"))
    setattr(client, method, upstream)
    result = await registry.execute_tool_cached(tool_name, **kwargs)
    assert result["retry_attempt"] == 3
    assert len(result["retry_failures"]) == 3
    assert result["error_code"] == "timeout"
    assert upstream.await_count == 3
    assert not registry.cache
    assert not registry.game_scoring_cache
    assert "private" not in json.dumps(result)


@pytest.mark.asyncio
async def test_permanent_transport_error_and_bad_feed_are_not_retried(registry):
    registry, client = registry
    client.get_game_feed_raw.side_effect = status_error(404)
    result = await registry.execute_tool("get_game_scoring", game_pk=GAME_ID)
    assert result["retry_attempt"] == 1
    assert result["error_code"] == "upstream_rejected"
    client.get_game_feed_raw.assert_awaited_once()
    client.get_game_feed_raw.reset_mock(side_effect=True)
    client.get_game_feed_raw.return_value = {**game_feed(), "gamePk": 999}
    result = await registry.execute_tool("get_game_scoring", game_pk=GAME_ID)
    assert not result["success"]
    client.get_game_feed_raw.assert_awaited_once()


@pytest.mark.asyncio
async def test_retry_after_and_exponential_backoff_are_used(registry, monkeypatch):
    registry, client = registry
    registry.tool_retry_backoff_ms = 500
    client.get_game_feed_raw.side_effect = [status_error(429, {"Retry-After": "2"}), TimeoutError(), game_feed()]
    sleep = AsyncMock()
    monkeypatch.setattr(tools.asyncio, "sleep", sleep)
    result = await registry.execute_tool_cached("get_game_scoring", game_pk=GAME_ID)
    assert result["success"]
    assert [call.args[0] for call in sleep.await_args_list] == [2.0, 1.0]
    cached = await registry.execute_tool_cached("get_game_scoring", game_pk=GAME_ID)
    assert cached["cached"]
    assert cached["retry_attempt"] == 3  # Original fetch provenance, not new attempts.
    assert cached["retry_failures"] == result["retry_failures"]
    assert cached["data"]["fetched_at"] == result["data"]["fetched_at"]
    assert client.get_game_feed_raw.await_count == 3


@pytest.mark.asyncio
async def test_disabled_retries_and_returned_failures(registry):
    registry, client = registry
    registry.tool_retries = 0
    client.get_game_feed_raw.side_effect = TimeoutError()
    result = await registry.execute_tool("get_game_scoring", game_pk=GAME_ID)
    assert result["retry_attempt"] == 1
    registry.tool_retries = 2
    execute = AsyncMock(return_value={"success": False, "error": "private", "data": {"secret": 1}})
    registry.tools["get_game_scoring"].execute = execute
    result = await registry.execute_tool("get_game_scoring", game_pk=GAME_ID)
    execute.assert_awaited_once()
    assert "private" not in json.dumps(result)
    assert "data" not in result


@pytest.mark.asyncio
async def test_registry_also_sanitizes_raised_exceptions(registry):
    registry, _ = registry
    registry.tools["get_game_scoring"].execute = AsyncMock(side_effect=ValueError("private input"))
    result = await registry.execute_tool("get_game_scoring", game_pk=GAME_ID)
    assert result["retry_attempt"] == 1
    assert "private" not in json.dumps(result)


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["fetch", "backoff"])
async def test_cancellation_stops_fetch_or_retry_sleep(registry, monkeypatch, stage):
    registry, client = registry
    entered, cleaned = asyncio.Event(), asyncio.Event()

    async def stalled(*args):
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            cleaned.set()

    if stage == "fetch":
        client.get_game_feed_raw.side_effect = stalled
    else:
        client.get_game_feed_raw.side_effect = TimeoutError()
        monkeypatch.setattr(tools.asyncio, "sleep", stalled)
    task = asyncio.create_task(registry.execute_tool_cached("get_game_scoring", game_pk=GAME_ID))
    await asyncio.wait_for(entered.wait(), 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert cleaned.is_set()
    client.get_game_feed_raw.assert_awaited_once()
    assert not registry.game_scoring_cache


@pytest.mark.asyncio
async def test_partial_game_evidence_is_not_retried_or_promoted(registry):
    registry, client = registry
    feed = game_feed()
    del feed["liveData"]["plays"]
    client.get_game_feed_raw.return_value = feed
    result = await registry.execute_tool_cached("get_game_scoring", game_pk=GAME_ID)
    assert result["success"]  # Scoreboard remains useful, timeline explicitly incomplete.
    assert result["data"]["timeline_complete"] is False
    assert result["data"]["home_score"] == 5
    assert result["retry_attempt"] == 1
    cached = await registry.execute_tool_cached("get_game_scoring", game_pk=GAME_ID)
    assert cached["data"] == result["data"]
    client.get_game_feed_raw.assert_awaited_once()