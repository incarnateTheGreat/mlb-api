from fastapi.testclient import TestClient

from app.main import app


client = TestClient(app)


def _response_schema(path: str) -> dict:
    openapi = client.get("/openapi.json").json()
    return openapi["paths"][path]["get"]["responses"]["200"]["content"][
        "application/json"
    ]["schema"]


def test_openapi_has_contract_schema_for_schedule() -> None:
    schema = _response_schema("/games/schedule")
    assert schema["$ref"].endswith("DailyScheduleResponseContract")


def test_openapi_has_contract_schema_for_schedule_range() -> None:
    schema = _response_schema("/games/schedule/range")
    assert schema["$ref"].endswith("ScheduleRangeResponseContract")


def test_openapi_has_contract_schema_for_schedule_raw() -> None:
    schema = _response_schema("/games/schedule/raw")
    assert schema["$ref"].endswith("ScheduleRawResponseContract")


def test_openapi_has_contract_schema_for_standings() -> None:
    schema = _response_schema("/standings")
    assert schema["$ref"].endswith("StandingsResponseContract")


def test_openapi_has_contract_schema_for_team_detailed() -> None:
    schema = _response_schema("/teams/{team_slug}/detailed")
    assert schema["$ref"].endswith("TeamDetailedResponseContract")


def test_openapi_has_nested_postseason_contract() -> None:
    schema = _response_schema("/postseason/{year}")
    assert schema["$ref"].endswith("PostseasonBracket")
    openapi = client.get("/openapi.json").json()
    models = openapi["components"]["schemas"]
    bracket = models["PostseasonBracket"]["properties"]
    assert bracket["schemaVersion"]["const"] == 1
    assert bracket["state"]["enum"] == ["ready", "pending", "partial", "unavailable", "none"]
    assert bracket["leagues"]["items"]["$ref"].endswith("PostseasonLeagueMetadata")
    assert bracket["series"]["items"]["$ref"].endswith("PostseasonSeries")
    assert bracket["qualifiers"]["items"]["$ref"].endswith("PostseasonQualifier")
    series = models["PostseasonSeries"]["properties"]
    assert series["round"]["enum"] == ["F", "D", "L", "W"]
    assert series["teams"]["items"]["$ref"].endswith("PostseasonTeam")
    assert series["games"]["items"]["$ref"].endswith("PostseasonGame")
    assert {item["type"] for item in models["PostseasonTeam"]["properties"]["seed"]["anyOf"]} == {"integer", "null"}
    assert "awayScore" in models["PostseasonGame"]["properties"]
    assert "perLeague" in models["PostseasonRoundFormat"]["properties"]
    year = openapi["paths"]["/postseason/{year}"]["get"]["parameters"][0]
    assert year["in"] == "path" and year["schema"]["minimum"] == 1903
    assert "maximum" not in year["schema"]  # upper bound checked at request time
