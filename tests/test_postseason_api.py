from datetime import timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.mlb_client import MLBStatsClient, get_mlb_client
from app.services.postseason.service import PostseasonService, get_postseason_service
from tests.postseason_helpers import NOW, FakeClient, world_payload


@pytest.fixture
def api():
    fake = FakeClient()
    service = PostseasonService(clock=lambda: NOW)
    previous = app.dependency_overrides.copy()
    app.dependency_overrides[get_mlb_client] = lambda: fake
    app.dependency_overrides[get_postseason_service] = lambda: service
    # No lifespan: these public read-only tests need neither PostgreSQL nor watchers.
    client = TestClient(app)
    yield client, fake, service
    client.close()
    app.dependency_overrides.clear()
    app.dependency_overrides.update(previous)
    service.cache.clear()


@pytest.mark.parametrize("year", ["1902", "2027", "garbage", "2026.5", "-1", "0"])
def test_invalid_years_422_without_source_calls(api, year):
    client, fake, _ = api
    assert client.get(f"/postseason/{year}").status_code == 422
    assert not fake.calls


@pytest.mark.parametrize(("year", "state"), [(1903, "unavailable"), (1904, "none"), (1994, "none"), (2026, "pending")])
def test_public_domain_responses_no_auth_and_no_browser_cache(api, year, state):
    client, fake, _ = api
    response = client.get(f"/postseason/{year}")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    data = response.json()
    assert data["state"] == state and data["year"] == year
    assert data["schemaVersion"] == 1 and data["champion"] is None
    assert data["fetchedAt"] == "2026-12-12T12:00:00.000Z"
    assert data["leagues"][0]["abbreviation"] == "AL"
    assert "fetched_at" not in data and "schema_version" not in data
    if state == "none":
        assert not fake.calls and data["series"] == []
    else:
        assert data["series"][-1]["league"] is None
        assert data["series"][-1]["winnerId"] is None


def test_ready_response_explicit_seed_nulls_and_nested_aliases(api):
    client, fake, _ = api
    fake.series = world_payload()
    response = client.get("/postseason/1968")
    assert response.status_code == 200
    data = response.json()
    assert data["state"] == "ready"
    assert data["champion"]["seed"] is None
    game = data["series"][0]["games"][0]
    assert game["awayScore"] == 0
    assert game["home"]["seed"] is None
    assert game["winnerId"] == 111
    assert game["ifNecessary"] is False and game["hasGameFeed"] is False


def test_current_year_limit_is_request_time_and_utc(api):
    client, fake, service = api
    service.clock = lambda: NOW.replace(year=2027, month=1, day=1, hour=1, tzinfo=timezone(timedelta(hours=2)))
    assert client.get("/postseason/2027").status_code == 422
    assert not fake.calls
    service.clock = lambda: NOW.replace(year=2027)
    assert client.get("/postseason/2027").status_code == 200


def test_router_upstream_failure_returns_safe_domain_state(api):
    client, fake, _ = api
    fake.series = httpx.ConnectError("secret")
    response = client.get("/postseason/2026")
    assert response.status_code == 200 and response.json()["state"] == "unavailable"
    assert "secret" not in response.text


async def test_transport_exact_paths_and_raw_standings_namespace():
    requests = []

    def handle(request):
        requests.append(request)
        if request.url.path.endswith("/series"):
            return httpx.Response(200, json={"series": []})
        return httpx.Response(200, json={"records": [{"rawRank": "unchanged"}]})

    client = MLBStatsClient()
    async with httpx.AsyncClient(base_url="https://statsapi.mlb.com/api/v1", transport=httpx.MockTransport(handle)) as http:
        client._client_v1 = http
        assert await client.get_postseason_series(2026) == {"series": []}
        raw = await client.get_regular_season_standings(2008)
        assert raw == {"records": [{"rawRank": "unchanged"}]}
        assert requests[0].url.path == "/api/v1/schedule/postseason/series"
        assert dict(requests[0].url.params) == {"sportId": "1", "season": "2026"}
        assert requests[1].url.path == "/api/v1/standings"
        assert dict(requests[1].url.params) == {"leagueId": "103,104", "season": "2008", "standingsTypes": "regularSeason"}
        assert requests[0].method == requests[1].method == "GET"
        # This method bypasses transformed/BDF caches; each explicit call is raw.
        await client.get_regular_season_standings(2008)
        assert len(requests) == 3
    await client.close()


@pytest.mark.parametrize("method", ["get_postseason_series", "get_regular_season_standings"])
async def test_transport_raises_http_errors(method):
    client = MLBStatsClient()
    async with httpx.AsyncClient(base_url="https://statsapi.mlb.com/api/v1", transport=httpx.MockTransport(
        lambda request: httpx.Response(503, json={"error": "unavailable"}),
    )) as http:
        client._client_v1 = http
        with pytest.raises(httpx.HTTPStatusError):
            await getattr(client, method)(2026)
    await client.close()


async def test_invalid_json_transport_becomes_domain_failure():
    client = MLBStatsClient()
    async with httpx.AsyncClient(base_url="https://statsapi.mlb.com/api/v1", transport=httpx.MockTransport(
        lambda request: httpx.Response(200, content=b"not-json"),
    )) as http:
        client._client_v1 = http
        result = await PostseasonService(clock=lambda: NOW).get_postseason(2026, client)
        assert result.state == "unavailable" and len(result.notices) == 2
    await client.close()
