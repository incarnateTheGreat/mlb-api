from datetime import timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.mlb_client import MLBStatsClient, get_mlb_client
from app.services.postseason.service import PostseasonService, get_postseason_service
from tests.postseason_helpers import NOW, FakeClient, raw_game, raw_series, world_payload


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
    assert game["startTime"] is None and "start_time" not in game
    assert game["inningLabel"] is None and "inning_label" not in game
    assert game["bases"] is None
    assert (game["balls"], game["strikes"], game["outs"]) == (None, None, None)


@pytest.mark.parametrize(("status", "detail", "state", "offense", "expected"), [
    ("Live", "In Progress", "Top", {"first": {"id": 660271}},
     {"first": True, "second": False, "third": False}),
    ("Live", "In Progress", "Bottom", {"second": {"id": 660271}, "third": {"id": 605141}},
     {"first": False, "second": True, "third": True}),
    ("Live", "In Progress", "Top", {"batter": {"id": 605141}},
     {"first": False, "second": False, "third": False}),
    ("Live", "In Progress", "Top", None, None),
    ("Live", "In Progress", "Top", {}, None),
    ("Live", "In Progress", "Middle", {"first": {"id": 660271}}, None),
    ("Live", "In Progress", "End", {"first": {"id": 660271}}, None),
    ("Live", "Delayed: Rain", "Top", {"first": {"id": 660271}}, None),
    ("Final", "Final", "Top", {"first": {"id": 660271}}, None),
    ("Preview", "Scheduled", "Top", {"first": {"id": 660271}}, None),
])
def test_game_bases_response_preserves_existing_fields(api, status, detail, state, offense, expected):
    client, fake, _ = api
    source = raw_game(status=status, detail=detail)
    source.update(
        linescore={
            "currentInning": 5, "inningState": state, "offense": offense,
            "balls": 4, "strikes": 3, "outs": 3,
        },
        gameDate="2026-10-01T20:08:00-04:00",
    )
    fake.series = {"series": [raw_series([source])]}

    response = client.get("/postseason/2026")

    assert response.status_code == 200
    game = response.json()["series"][-1]["games"][0]
    assert game["bases"] == expected
    assert game["status"] == detail
    assert game["startTime"] == "2026-10-02T00:08:00Z"
    assert game["inningLabel"] == (f"{state} 5th" if status == "Live" else None)
    active = status == "Live" and detail == "In Progress" and state in ("Top", "Bottom")
    assert (game["balls"], game["strikes"], game["outs"]) == ((4, 3, 3) if active else (None, None, None))
    assert sorted(fake.calls) == [("series", 2026), ("standings", 2026)]


@pytest.mark.parametrize(("counts", "expected"), [
    ({"balls": 0, "strikes": 0, "outs": 0}, (0, 0, 0)),
    ({"balls": 4, "strikes": 3, "outs": 3}, (4, 3, 3)),
    ({"balls": 3, "strikes": 2, "outs": 2}, (3, 2, 2)),
    ({"balls": True, "strikes": False, "outs": True}, (None, None, None)),
    ({"balls": 1.0, "strikes": "2", "outs": []}, (None, None, None)),
    ({"balls": 5, "strikes": 4, "outs": 4}, (None, None, None)),
    ({"balls": -1, "strikes": -1, "outs": -1}, (None, None, None)),
    ({"balls": None, "strikes": None, "outs": None}, (None, None, None)),
    ({"balls": 2, "strikes": "bad", "outs": 0}, (2, None, 0)),
    ({"strikes": 2}, (None, 2, None)),
    ({}, (None, None, None)),
])
def test_game_counts_response_validates_each_field_without_default_zeros(api, counts, expected):
    client, fake, _ = api
    source = raw_game(status="Live", detail="In Progress")
    source["linescore"] = {
        "currentInning": 5,
        "inningState": "Top",
        "offense": {"first": {"id": 660271}},
        **counts,
    }
    fake.series = {"series": [raw_series([source])]}

    response = client.get("/postseason/2026")

    assert response.status_code == 200
    game = response.json()["series"][-1]["games"][0]
    assert (game["balls"], game["strikes"], game["outs"]) == expected
    assert game["bases"] == {"first": True, "second": False, "third": False}
    assert game["inningLabel"] == "Top 5th"
    assert game["status"] == "In Progress"
    assert sorted(fake.calls) == [("series", 2026), ("standings", 2026)]


@pytest.mark.parametrize(("status", "detail", "linescore", "expected"), [
    ("Live", "In Progress", {"currentInning": 5, "inningState": "Top"}, "Top 5th"),
    ("Live", "In Progress", {"currentInning": 5, "inningState": "Bottom"}, "Bottom 5th"),
    ("Live", "In Progress", {"currentInning": 5, "inningState": "Middle"}, "Middle 5th"),
    ("Live", "In Progress", {"currentInning": 5, "inningState": "End"}, "End 5th"),
    ("Live", "Delayed: Rain", {"currentInning": 5, "inningState": "Top"}, "Top 5th"),
    ("Final", "Final", {"currentInning": 9, "inningState": "End"}, None),
    ("Preview", "Scheduled", {"currentInning": 1, "inningState": "Top"}, None),
    ("Live", "In Progress", None, None),
    ("Live", "In Progress", {"currentInning": True, "inningState": "Top"}, None),
])
def test_game_inning_label_response_preserves_status_and_start_time(api, status, detail, linescore, expected):
    client, fake, _ = api
    fake.series = world_payload(1)
    source = fake.series["series"][0]["games"][0]
    source.update(
        status={"abstractGameState": status, "detailedState": detail},
        linescore=linescore,
        gameDate="2026-10-01T20:08:00-04:00",
    )

    response = client.get("/postseason/2026")

    assert response.status_code == 200
    game = response.json()["series"][-1]["games"][0]
    assert game["inningLabel"] == expected
    assert game["status"] == detail
    assert game["startTime"] == "2026-10-02T00:08:00Z"
    assert "inning_label" not in game


@pytest.mark.parametrize("status", ["Preview", "Live", "Final"])
@pytest.mark.parametrize("tbd_location", ["game", "status"])
@pytest.mark.parametrize("tbd", [False, True])
def test_game_start_time_response_is_utc_or_null_for_tbd(api, status, tbd_location, tbd):
    client, fake, _ = api
    fake.series = world_payload(1)
    source = fake.series["series"][0]["games"][0]
    source["gameDate"] = "2026-10-01T20:08:00-04:00"
    source["status"] = {"abstractGameState": status}

    if tbd_location == "game":
        source["startTimeTBD"] = tbd
    else:
        source["status"]["startTimeTBD"] = tbd

    response = client.get("/postseason/2026")

    assert response.status_code == 200
    game = response.json()["series"][-1]["games"][0]
    assert game["startTime"] == (None if tbd else "2026-10-02T00:08:00Z")
    assert game["date"] == "2026-10-01"
    assert "start_time" not in game


@pytest.mark.parametrize("timestamp", [None, "", "invalid", "1903-10-01", "1903-10-01T15:00:00"])
def test_historical_unknown_start_time_response_preserves_official_date(api, timestamp):
    client, fake, _ = api
    fake.series = world_payload(5)

    for source in fake.series["series"][0]["games"]:
        source["officialDate"] = "1903-10-01"
        source["gameDate"] = timestamp

    response = client.get("/postseason/1903")

    assert response.status_code == 200
    data = response.json()
    assert data["state"] == "ready"

    for game in data["series"][0]["games"]:
        assert game["startTime"] is None
        assert game["date"] == "1903-10-01"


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
        assert dict(requests[0].url.params) == {"sportId": "1", "season": "2026", "hydrate": "linescore"}
        assert requests[1].url.path == "/api/v1/standings"
        assert dict(requests[1].url.params) == {"leagueId": "103,104", "season": "2008", "standingsTypes": "regularSeason"}
        assert requests[0].method == requests[1].method == "GET"
        # This method bypasses transformed/BDF caches; each explicit call is raw.
        await client.get_regular_season_standings(2008)
        assert len(requests) == 3
    await client.close()


async def test_hydrated_innings_reach_service_without_per_game_requests():
    requests = []
    games = [raw_game(1, status="Live", detail="In Progress"), raw_game(2, status="Live", detail="Delayed: Rain")]
    games[0]["linescore"] = {"currentInning": 5, "inningState": "Bottom"}
    games[1]["linescore"] = {"currentInning": 11, "inningState": "Middle"}
    for game in games:
        game["linescore"]["offense"] = {"first": {"id": 660271}}
        game["linescore"].update(balls=4, strikes=3, outs=3)

    def handle(request):
        requests.append(request)

        if request.url.path == "/api/v1/schedule/postseason/series":
            assert dict(request.url.params) == {"sportId": "1", "season": "2026", "hydrate": "linescore"}
            return httpx.Response(200, json={"series": [raw_series(games)]})

        assert request.url.path == "/api/v1/standings"
        return httpx.Response(200, json={"records": []})

    client = MLBStatsClient()

    async with httpx.AsyncClient(base_url="https://statsapi.mlb.com/api/v1", transport=httpx.MockTransport(handle)) as http:
        client._client_v1 = http
        bracket = await PostseasonService(clock=lambda: NOW).get_postseason(2026, client)

    await client.close()

    assert len(requests) == 2  # One hydrated series request plus existing standings.
    assert bracket.has_live_games
    assert [game.inning_label for game in bracket.series[-1].games] == ["Bottom 5th", "Middle 11th"]
    assert [game.status for game in bracket.series[-1].games] == ["In Progress", "Delayed: Rain"]
    assert bracket.series[-1].games[0].bases.model_dump() == {"first": True, "second": False, "third": False}
    assert bracket.series[-1].games[1].bases is None
    assert [(game.balls, game.strikes, game.outs) for game in bracket.series[-1].games] == [
        (4, 3, 3), (None, None, None),
    ]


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
