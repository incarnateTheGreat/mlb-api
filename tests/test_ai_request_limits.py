"""Offline contract, direct-ASGI body boundary, and process-local quota tests."""

import asyncio
import json
import socket
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.middleware import CSRFMiddleware
from app.middleware.ai_request_limits import AIRequestLimitsMiddleware
from app.models.analysis import CopilotContext, CopilotRequest, CopilotResponse
from app.services import rate_limiter as rate_module


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """No accidental outbound sockets, including provider/database connections."""
    def forbidden(*args, **kwargs):
        raise AssertionError("Network access is forbidden in safeguard tests")

    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)


@pytest.mark.parametrize("field", ["game_pk", "game_id", "team_id", "player_id"])
@pytest.mark.parametrize("value", [True, False, 0, -1, "123", 1.0])
def test_context_selectors_are_positive_strict_integers(field, value):
    with pytest.raises(ValidationError):
        CopilotContext.model_validate({field: value})


@pytest.mark.parametrize("season", [True, "2024", 2024.0, 1899, 2101])
def test_context_season_is_strict_and_bounded(season):
    with pytest.raises(ValidationError):
        CopilotContext(season=season)


@pytest.mark.parametrize("season", [1900, 2024, 2100])
def test_context_accepts_valid_season(season):
    assert CopilotContext(season=season).season == season


@pytest.mark.parametrize("field", ["start_date", "end_date"])
@pytest.mark.parametrize("value", [
    "2023-02-29", "2024-02-30", "2024-13-01", "20240101", "2024-W01-1",
    "2024-1-01", "2024-01-01T00:00:00", "secret-not-a-date", 20240101,
    date(2024, 1, 1),
])
def test_context_dates_are_real_iso_date_strings(field, value):
    with pytest.raises(ValidationError):
        CopilotContext.model_validate({field: value})


@pytest.mark.parametrize("context", [
    {"game_pk": 1, "game_id": 2},
    {"game_pk": 1, "team_id": 2},
    {"game_id": 1, "player_id": 2},
    {"team_id": 1, "player_id": 2},
    {"team_id": 1, "start_date": "2024-01-02", "end_date": "2024-01-01"},
    {"start_date": "2024-01-01", "end_date": "2025-01-02"},
    {"split_type": "month"},
    {"unknown": "secret"},
])
def test_context_rejects_conflicts_unknown_fields_and_bad_ranges(context):
    with pytest.raises(ValidationError):
        CopilotContext.model_validate(context)


@pytest.mark.parametrize("context", [
    {}, {"team_id": 1}, {"player_id": 1}, {"game_id": 1},
    {"game_pk": 1, "game_id": 1}, {"start_date": "2024-02-29"},
    {"team_id": 1, "end_date": "2024-02-29"}, {"season": 2024},
    {"split_type": "season"}, {"split_type": "hitting"},
    {"split_type": "pitching"}, {"split_type": "pitcher"},
    {"start_date": "2024-01-01", "end_date": "2025-01-01"},
    {"start_date": "2024-01-01", "end_date": "2024-01-01"},
])
def test_context_accepts_partial_data_without_fabricating_fields(context):
    parsed = CopilotContext.model_validate(context)
    assert parsed.model_dump(exclude_none=True) == context


@pytest.mark.parametrize("data", [
    {"query": ""}, {"query": " \n\t "}, {"query": "x" * 2001},
    {"mode": "unknown"}, {"session_id": "x" * 129}, {"secret": "credential"},
    {"context": {"unexpected": "credential"}},
    {"max_tokens": 99}, {"max_tokens": 4097},
])
def test_request_rejects_out_of_contract_inputs(data):
    with pytest.raises(ValidationError):
        CopilotRequest.model_validate({"query": "Baseball?", **data})


@pytest.mark.parametrize("mode", ["auto", "tool", "rag", "hybrid"])
def test_request_strips_strings_and_types_context(mode):
    request = CopilotRequest(
        query=" \n Baseball? \t", session_id="  metadata  ", mode=mode,
        context={"team_id": 1},
    )
    assert request.query == "Baseball?"
    assert request.session_id == "metadata"
    assert isinstance(request.context, CopilotContext)
    assert request.context.start_date is None
    assert request.context.end_date is None
    assert CopilotRequest(query="x" * 2000, session_id="s" * 128).context is None


@pytest.mark.parametrize("status", [
    "answered", "partial", "insufficient_evidence", "refused",
    "clarification_required", "unavailable",
])
def test_response_status_and_separate_policy_tokens(status):
    data = dict(
        request_id="offline", answer="Answer", model_info={"total_tokens": 10},
        timing={"total_ms": 1}, query_mode="tool",
    )
    default = CopilotResponse.model_validate(data)
    assert (default.status, default.reason, default.policy_tokens) == ("answered", None, 0)
    response = CopilotResponse.model_validate({**data, "status": status, "policy_tokens": 7})
    assert response.policy_tokens == 7
    assert response.model_info.total_tokens == 10
    with pytest.raises(ValidationError):
        CopilotResponse.model_validate({**data, "status": "invented"})


@pytest.fixture
def settings_factory(monkeypatch):
    # Ignore developer credentials/configuration, including the local dotenv file.
    for field in Settings.model_fields:
        monkeypatch.delenv(field, raising=False)
        monkeypatch.delenv(field.upper(), raising=False)

    def make(**kwargs):
        return Settings(_env_file=None, database_url="postgresql://unused/offline", **kwargs)

    return make


POSITIVE_SETTINGS = {
    "copilot_max_request_bytes": 16384,
    "copilot_request_body_timeout_ms": 5000,
    "copilot_max_concurrent_requests": 4,
    "copilot_global_requests_per_minute": 120,
    "copilot_global_requests_per_hour": 1200,
    "copilot_policy_timeout_ms": 3000,
    "copilot_policy_max_tokens": 128,
    "rag_max_context_chars": 12000,
    "copilot_max_total_latency_ms": 30000,
    "copilot_model_timeout_ms": 12000,
}


def test_safeguard_setting_defaults(settings_factory):
    settings = settings_factory()
    assert settings.copilot_trace_enabled is False
    for name, value in POSITIVE_SETTINGS.items():
        assert getattr(settings, name) == value


@pytest.mark.parametrize("name", POSITIVE_SETTINGS)
@pytest.mark.parametrize("value", [0, -1])
def test_safeguard_settings_must_be_positive(settings_factory, name, value):
    with pytest.raises(ValidationError):
        settings_factory(**{name: value})


def test_policy_max_tokens_upper_bound(settings_factory):
    assert settings_factory(copilot_policy_max_tokens=256).copilot_policy_max_tokens == 256
    with pytest.raises(ValidationError):
        settings_factory(copilot_policy_max_tokens=257)


def scope_for(path="/analysis/copilot/query", method="POST", headers=()):
    return {"type": "http", "path": path, "method": method, "headers": list(headers)}


class ASGIProbe:
    """Small deterministic transport: no server, providers, or application lifespan."""

    def __init__(self, chunks=()):
        self.messages = [
            {"type": "http.request", "body": chunk, "more_body": i < len(chunks) - 1}
            for i, chunk in enumerate(chunks)
        ]
        self.reads = 0
        self.sent = []
        self.received = []
        self.called = False

    async def receive(self):
        self.reads += 1
        if self.messages:
            return self.messages.pop(0)
        return {"type": "http.disconnect"}

    async def send(self, message):
        self.sent.append(message)

    async def app(self, scope, receive, send):
        self.called = True
        while True:
            message = await receive()
            self.received.append(message)
            if not message.get("more_body", False):
                break
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    @property
    def status(self):
        return self.sent[0]["status"]

    def middleware(self, **kwargs):
        return AIRequestLimitsMiddleware(
            self.app, **{"max_request_bytes": 16384, "body_timeout_ms": 5000, **kwargs}
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/analysis", "/analysis/", "/analysis/custom", "/analysis/custom/"])
async def test_declared_oversized_body_rejected_before_receive_or_csrf(path):
    probe = ASGIProbe([b"secret"])
    middleware = AIRequestLimitsMiddleware(
        CSRFMiddleware(probe.app), max_request_bytes=16384, body_timeout_ms=5000,
    )
    await middleware(
        scope_for(path, headers=[(b"content-length", b"16385")]), probe.receive, probe.send,
    )
    assert probe.status == 413
    assert probe.reads == 0
    assert not probe.called
    assert b"secret" not in probe.sent[-1]["body"]


@pytest.mark.asyncio
@pytest.mark.parametrize("headers", [[], [(b"content-length", b"1")]])
@pytest.mark.parametrize("chunks", [[b"s" * 16385], [b"s" * 8192, b"s" * 8192, b"secret"]])
async def test_actual_size_is_bounded_even_without_or_with_false_declaration(headers, chunks):
    probe = ASGIProbe(chunks)
    await probe.middleware()(scope_for(headers=headers), probe.receive, probe.send)
    assert probe.status == 413
    assert not probe.called
    assert json.loads(probe.sent[-1]["body"]) == {"detail": "Request body too large"}


@pytest.mark.asyncio
@pytest.mark.parametrize("headers, status", [
    ([(b"content-length", b"9" * 5000)], 413),
    ([(b"content-length", b"-1")], 400),
    ([(b"content-length", b"secret")], 400),
    ([(b"content-length", b"1"), (b"content-length", b"2")], 400),
])
async def test_unsafe_content_length_is_rejected_without_echoing(headers, status):
    probe = ASGIProbe()
    await probe.middleware()(scope_for(headers=headers), probe.receive, probe.send)
    assert probe.status == status
    assert probe.reads == 0
    assert not probe.called
    assert b"secret" not in probe.sent[-1]["body"]


@pytest.mark.asyncio
@pytest.mark.parametrize("chunks", [[b""], [b"a" * 8192, b"b" * 8192]])
async def test_body_at_limit_is_replayed_exactly_once(chunks):
    probe = ASGIProbe(chunks)

    async def inner(scope, receive, send):
        await probe.app(scope, receive, send)
        assert await receive() == {"type": "http.disconnect"}

    middleware = AIRequestLimitsMiddleware(inner, max_request_bytes=16384, body_timeout_ms=5000)
    await middleware(scope_for(), probe.receive, probe.send)
    assert probe.status == 204
    assert probe.received == [{"type": "http.request", "body": b"".join(chunks), "more_body": False}]


@pytest.mark.asyncio
async def test_total_body_timeout_is_not_reset_between_chunks():
    probe = ASGIProbe()
    reads = 0

    async def trickle():
        nonlocal reads
        reads += 1
        await asyncio.sleep(0.01)
        return {"type": "http.request", "body": b"s", "more_body": True}

    await asyncio.wait_for(
        probe.middleware(body_timeout_ms=50)(scope_for(), trickle, probe.send), timeout=1,
    )
    assert probe.status == 408
    assert not probe.called
    assert reads >= 1
    assert json.loads(probe.sent[-1]["body"]) == {"detail": "Request body read timed out"}


@pytest.mark.asyncio
async def test_timeout_on_first_read():
    probe = ASGIProbe()

    async def stalled():
        await asyncio.Event().wait()

    await probe.middleware(body_timeout_ms=10)(scope_for(), stalled, probe.send)
    assert probe.status == 408
    assert not probe.called


@pytest.mark.asyncio
async def test_timeout_only_applies_to_body_not_inner_application():
    probe = ASGIProbe([b"{}"])

    async def inner(scope, receive, send):
        await asyncio.sleep(0.02)
        await probe.app(scope, receive, send)

    await AIRequestLimitsMiddleware(inner, max_request_bytes=16384, body_timeout_ms=5)(
        scope_for(), probe.receive, probe.send,
    )
    assert probe.status == 204


@pytest.mark.asyncio
async def test_client_disconnect_does_not_invoke_inner_app():
    probe = ASGIProbe()
    await probe.middleware()(scope_for(), probe.receive, probe.send)
    assert not probe.called
    assert probe.sent == []


@pytest.mark.asyncio
@pytest.mark.parametrize("path, method", [
    ("/health", "POST"), ("/analysis-other", "POST"), ("/analysis/custom", "GET"),
    ("/analysis/custom", "OPTIONS"),
])
async def test_unrelated_requests_are_not_buffered_or_limited(path, method):
    probe = ASGIProbe([b"s" * 16385, b"next"])
    await probe.middleware()(
        scope_for(path, method, [(b"content-length", b"999999")]), probe.receive, probe.send,
    )
    assert probe.status == 204
    assert len(probe.received) == 2  # Original stream, not a consolidated buffer.


@pytest.mark.asyncio
@pytest.mark.parametrize("scope_type", ["websocket", "lifespan"])
async def test_non_http_scopes_pass_through_untouched(scope_type):
    probe = ASGIProbe()

    async def inner(scope, receive, send):
        assert scope["type"] == scope_type
        assert receive == probe.receive
        assert send == probe.send
        probe.called = True

    middleware = AIRequestLimitsMiddleware(inner, max_request_bytes=1, body_timeout_ms=1)
    await middleware({"type": scope_type}, probe.receive, probe.send)
    assert probe.called
    assert probe.reads == 0


@pytest.fixture
def limiter_factory(monkeypatch, settings_factory):
    clock = [1000.0]
    monkeypatch.setattr(rate_module, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    def make(**kwargs):
        settings = settings_factory(**kwargs)
        monkeypatch.setattr(rate_module, "get_settings", lambda: settings)
        return rate_module.RateLimiter()

    return make, clock


@pytest.mark.parametrize("exhausted", ["minute", "hour", "global_minute", "global_hour"])
def test_denial_never_charges_other_quotas(limiter_factory, exhausted):
    make, _ = limiter_factory
    limiter = make()
    assert limiter.is_allowed("trusted")[0]
    buckets = {
        "minute": limiter.minute_buckets["trusted"],
        "hour": limiter.hour_buckets["trusted"],
        "global_minute": limiter.global_minute_bucket,
        "global_hour": limiter.global_hour_bucket,
    }
    buckets[exhausted].tokens = 0
    before = {name: bucket.tokens for name, bucket in buckets.items()}
    allowed, metadata = limiter.is_allowed("trusted")
    assert allowed is False
    assert metadata[f"{exhausted}_allowed"] == "false"
    assert {name: bucket.tokens for name, bucket in buckets.items()} == before


@pytest.mark.parametrize("setting, reason", [
    ("copilot_global_requests_per_minute", "global_minute"),
    ("copilot_global_requests_per_hour", "global_hour"),
])
def test_global_budget_cannot_be_bypassed_by_rotating_identity(limiter_factory, setting, reason):
    make, _ = limiter_factory
    limiter = make(**{setting: 2})
    assert limiter.is_allowed("one")[0]
    assert limiter.is_allowed("two")[0]
    allowed, metadata = limiter.is_allowed("three")
    assert not allowed
    assert metadata["limit_exceeded"] == reason
    assert "three" not in limiter.minute_buckets
    assert "three" not in limiter.hour_buckets


def test_identity_maps_have_a_hard_cap_and_cleanup(limiter_factory):
    make, clock = limiter_factory
    limiter = make(
        copilot_global_requests_per_minute=20000, copilot_global_requests_per_hour=20000,
    )
    assert limiter.MAX_IDENTITIES == 10000
    for i in range(10000):
        assert limiter.is_allowed(str(i))[0]
    before = limiter.global_hour_bucket.tokens
    assert limiter.is_allowed("new") == (False, {"limit_exceeded": "identity_capacity"})
    assert len(limiter.minute_buckets) == len(limiter.hour_buckets) == 10000
    assert limiter.global_hour_bucket.tokens == before
    assert limiter.is_allowed("0")[0]  # Existing identities still work at capacity.
    clock[0] += 7201
    assert limiter.is_allowed("new")[0]
    assert set(limiter.minute_buckets) == set(limiter.hour_buckets) == {"new"}


def test_buckets_refill_with_monotonic_time(limiter_factory):
    make, clock = limiter_factory
    limiter = make(
        copilot_rate_limit_requests_per_minute=1,
        copilot_rate_limit_requests_per_hour=1,
    )
    assert limiter.is_allowed()[0]
    assert not limiter.is_allowed()[0]
    clock[0] += 60
    assert not limiter.is_allowed()[0]  # Minute refill must not charge the hour.
    assert limiter.minute_buckets["default"].tokens == 1
    clock[0] += 3540
    assert limiter.is_allowed()[0]


def test_concurrent_checks_atomically_share_global_budget(limiter_factory):
    make, _ = limiter_factory
    limiter = make(copilot_global_requests_per_minute=7)
    with ThreadPoolExecutor(max_workers=12) as executor:
        results = list(executor.map(limiter.is_allowed, [str(i) for i in range(100)]))
    assert sum(allowed for allowed, _ in results) == 7
    assert limiter.global_minute_bucket.tokens == 0
    assert limiter.global_hour_bucket.tokens == 1200 - 7
    assert len(limiter.minute_buckets) == len(limiter.hour_buckets) == 7


def test_disabled_limiter_does_not_allocate_or_charge(limiter_factory):
    make, _ = limiter_factory
    limiter = make(copilot_rate_limit_enabled=False)
    assert limiter.is_allowed("trusted")[0]
    assert not limiter.minute_buckets
    assert not limiter.hour_buckets
    assert limiter.global_minute_bucket.tokens == 120


def test_quota_metadata_does_not_echo_identity(limiter_factory):
    make, _ = limiter_factory
    _, metadata = make().is_allowed("private-server-identity")
    assert "session_id" not in metadata
    assert "private-server-identity" not in str(metadata)