import json
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app
from scripts.export_openapi import main as export_openapi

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


def test_openapi_has_contract_schema_for_division_race() -> None:
    schema = _response_schema("/standings/race")
    assert schema["$ref"].endswith("DivisionRaceResponseContract")


def test_openapi_has_contract_schema_for_win_probability() -> None:
    schema = _response_schema("/games/{game_id}/win-probability")
    assert schema["$ref"].endswith("WinProbabilityResponseContract")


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
    game = models["PostseasonGame"]
    assert {item["type"] for item in game["properties"]["startTime"]["anyOf"]} == {"string", "null"}
    assert "startTime" not in game["required"]
    assert "start_time" not in game["properties"]
    assert {item["type"] for item in game["properties"]["inningLabel"]["anyOf"]} == {"string", "null"}
    assert "inningLabel" not in game["required"]
    assert "inning_label" not in game["properties"]
    assert game["properties"]["bases"]["anyOf"] == [
        {"$ref": "#/components/schemas/PostseasonBases"}, {"type": "null"},
    ]
    assert "bases" not in game["required"]
    bases = models["PostseasonBases"]
    assert bases["required"] == ["first", "second", "third"]
    assert set(bases["properties"]) == {"first", "second", "third"}
    assert all(field["type"] == "boolean" for field in bases["properties"].values())
    assert bases["additionalProperties"] is False

    for field, maximum in (("balls", 4), ("strikes", 3), ("outs", 3)):
        assert game["properties"][field]["anyOf"] == [
            {"type": "integer", "minimum": 0, "maximum": maximum}, {"type": "null"},
        ]
        assert field not in game["required"]

    assert "perLeague" in models["PostseasonRoundFormat"]["properties"]
    year = openapi["paths"]["/postseason/{year}"]["get"]["parameters"][0]
    assert year["in"] == "path" and year["schema"]["minimum"] == 1903
    assert "maximum" not in year["schema"]  # upper bound checked at request time


def test_exported_postseason_game_contract_matches_artifact() -> None:
    # Exercise the real exporter without rewriting the checked-in artifact.
    with patch("scripts.export_openapi.Path.write_text", autospec=True) as write_text:
        export_openapi()

    write_text.assert_called_once()
    generated = json.loads(write_text.call_args.args[1])
    artifact = Path(__file__).resolve().parents[1] / "openapi.json"
    saved = json.loads(artifact.read_text(encoding="utf-8"))

    for model in ("PostseasonGame", "PostseasonBases"):
        assert generated["components"]["schemas"][model] == saved["components"]["schemas"][model]
