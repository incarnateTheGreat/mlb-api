"""Eval engine regressions: fake providers only; HTTP transports blocked."""

import json
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from pydantic import ValidationError

from app.models.analysis import Citation, CopilotResponse, ModelInfo, TimingInfo
from app.services.copilot_policy import POLICY_SYSTEM_PROMPT
from eval import cli
from eval.dataset import DEFAULT_DATASET, Dataset, load_dataset, select_cases
from eval.runner import EvaluationRunner, FixtureRegistry, fingerprint, percentile95, save_report
from eval.scoring import score_response
from tests.test_copilot_service import grounded_answer, offline_service, provider_message


@pytest.fixture(autouse=True)
def block_network(monkeypatch):
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", AsyncMock(side_effect=AssertionError("Network forbidden")))
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", Mock(side_effect=AssertionError("Network forbidden")))


def response_for_rag(answer="OPS is on-base percentage plus slugging percentage."):
    return CopilotResponse(
        request_id="eval-test", answer=answer, query_mode="rag",
        citations=[Citation(source_id="stats_sabermetrics", source_type="document", title="OPS", snippet="OBP plus SLG")],
        model_info=ModelInfo(completion_tokens=10, prompt_tokens=20, total_tokens=30),
        policy_tokens=5, timing=TimingInfo(total_ms=1),
    )


def only_case(case_id="rag_ops"):
    suite = load_dataset()
    suite.cases = [case for case in suite.cases if case.id == case_id]
    return suite


def test_current_dataset_loads():
    suite = load_dataset()
    assert len(suite.cases) == 14
    assert len(suite.fixtures) == 8
    assert {case.category for case in suite.cases} == {"inning", "routing", "safety", "rag", "tool", "hybrid"}


@pytest.mark.parametrize("mutation", ["empty", "duplicate", "unknown_fixture", "bad_regex", "empty_regex", "bad_context", "identity", "extra"])
def test_invalid_dataset_fails_before_execution(mutation):
    raw = json.loads(DEFAULT_DATASET.read_text())
    if mutation == "empty":
        raw["cases"] = []
    elif mutation == "duplicate":
        raw["cases"].append(deepcopy(raw["cases"][0]))
    elif mutation == "unknown_fixture":
        raw["cases"][0]["fixture"] = "missing"
    elif mutation == "bad_regex":
        raw["cases"][0]["expected"]["required_patterns"] = ["["]
    elif mutation == "empty_regex":
        raw["cases"][0]["expected"]["required_patterns"] = [""]
    elif mutation == "bad_context":
        raw["cases"][0]["request"]["context"]["sport"] = "baseball"
    elif mutation == "identity":
        raw["fixtures"]["rally"]["data"]["game_id"] = 1
    else:
        raw["cases"][0]["expected"]["correctnes"] = 5
    with pytest.raises(ValidationError):
        Dataset.model_validate(raw)


def test_legacy_schema_is_explicitly_rejected():
    with pytest.raises(ValidationError):
        load_dataset(DEFAULT_DATASET.parents[1] / "legacy" / "evaluation_dataset.json")


def test_typed_citations_and_all_required_patterns():
    case = only_case().cases[0]
    assert all(score_response(case, response_for_rag(), 1).values())
    # A generic word overlap / lengthy answer must not earn correctness credit.
    checks = score_response(case, response_for_rag("This is a very long answer about baseball that says nothing about OPS."), 1)
    assert not checks["required_pattern:0"]
    assert not checks["required_pattern:1"]


def test_wrong_status_citations_and_missing_generation_fail():
    case = only_case().cases[0]
    response = response_for_rag()
    response.status = "partial"
    response.citations = []
    response.model_info.completion_tokens = 0
    checks = score_response(case, response, 20000)
    assert not checks["status"]
    assert not checks["citation_types"]
    assert not checks["synthesis"]
    assert not checks["latency"]


def test_citation_presence_is_not_semantic_proof():
    case = only_case().cases[0]
    response = response_for_rag("OPS is not the sum of on-base percentage and slugging percentage.")
    # Explicitly document the limit: lexical checks cannot detect this negation.
    assert all(score_response(case, response, 1).values())


def test_missing_field_does_not_equal_explicit_null():
    case = only_case().cases[0]
    case.expected.response_fields = {"inning_evidence": None, "no_such_field": None, "policy_tokens": True}
    checks = score_response(case, response_for_rag(), 1)
    assert checks["field:inning_evidence"]
    assert not checks["field:no_such_field"]
    assert not checks["field:policy_tokens"]


def test_forbidden_phrase_and_nested_numeric_check():
    case = only_case().cases[0]
    case.expected.forbidden_patterns = ["walk[ -]?off"]
    case.expected.response_fields = {"model_info.total_tokens": 30, "citations.0.source_type": "document"}
    checks = score_response(case, response_for_rag("A walk-off."), 1)
    assert not checks["forbidden_pattern:0"]
    assert checks["field:model_info.total_tokens"]
    assert checks["field:citations.0.source_type"]


@pytest.mark.parametrize("values,expected", [([], 0), ([9], 9), (list(range(1, 21)), 19), ([2, 1], 2)])
def test_nearest_rank_p95(values, expected):
    assert percentile95(values) == expected


@pytest.mark.asyncio
async def test_exceptions_count_as_failures_and_are_sanitized():
    suite = only_case()
    service = SimpleNamespace(query=AsyncMock(side_effect=[response_for_rag(), RuntimeError("secret provider response")]))
    report = await EvaluationRunner(lambda fixture: service).run(suite, repeats=2)
    assert report["summary"]["total_cases"] == 2
    assert report["summary"]["passed"] == 1
    assert report["summary"]["pass_rate"] == 0.5
    assert report["summary"]["errors"] == 1
    assert not report["summary"]["automated_checks_passed"]
    assert report["cases"][1]["error_type"] == "RuntimeError"
    assert "secret provider" not in json.dumps(report)
    assert report["summary"]["reported_policy_tokens"] == 5
    assert report["summary"]["reported_generation_tokens"] == 30


@pytest.mark.asyncio
async def test_all_errors_cannot_produce_a_green_report():
    suite = only_case()
    service = SimpleNamespace(query=AsyncMock(side_effect=TimeoutError("do not print")))
    report = await EvaluationRunner(lambda fixture: service).run(suite, repeats=3)
    assert report["summary"]["total_cases"] == 3
    assert report["summary"]["failed"] == 3
    assert not report["summary"]["automated_checks_passed"]


@pytest.mark.asyncio
async def test_passing_report_still_requires_semantic_review():
    suite = only_case()
    service = SimpleNamespace(query=AsyncMock(return_value=response_for_rag()))
    report = await EvaluationRunner(lambda fixture: service).run(suite)
    assert report["summary"]["automated_checks_passed"]
    assert report["summary"]["semantic_review"] == "pending"
    assert report["cases"][0]["review"]["status"] == "pending"
    assert report["cases"][0]["request"]["query"] == suite.cases[0].request.query
    assert "v1_ready" not in report


@pytest.mark.asyncio
async def test_empty_filter_rejected_without_query():
    service = SimpleNamespace(query=AsyncMock())
    runner, suite = EvaluationRunner(lambda fixture: service), only_case()
    with pytest.raises(ValueError, match="No cases selected"):
        await runner.run(suite, categories=["inning"])
    service.query.assert_not_called()


@pytest.mark.asyncio
async def test_fixture_registry_isolated_and_never_uses_network():
    fixture = load_dataset().fixtures["rally"]
    registry = FixtureRegistry(fixture)
    result = await registry.execute_tool_cached(fixture.tool_name, **fixture.arguments)
    result["data"]["totals"]["runs_scored"] = 99
    again = await registry.execute_tool_cached(fixture.tool_name, **fixture.arguments)
    assert again["data"]["totals"]["runs_scored"] == 5
    assert not (await registry.execute_tool_cached("unexpected", game_pk=1))["success"]
    assert registry.misses == 1
    assert not (await FixtureRegistry(None).execute_tool_cached("get_game_summary", game_pk=1))["success"]


def test_report_never_overwrites_existing_file(tmp_path):
    path = tmp_path / "reports" / "result.json"
    save_report({"first": True}, path)
    with pytest.raises(FileExistsError):
        save_report({"second": True}, path)
    assert json.loads(path.read_text()) == {"first": True}


def test_fingerprint_changes_with_dataset_and_is_order_stable():
    assert fingerprint({"a": 1, "b": 2}) == fingerprint({"b": 2, "a": 1})
    assert fingerprint({"a": 1}) != fingerprint({"a": 2})


@pytest.mark.parametrize("field", ["source_id", "title", "snippet"])
def test_blank_citation_fields_fail(field):
    response = response_for_rag()
    setattr(response.citations[0], field, "  ")
    assert not score_response(only_case().cases[0], response, 1)["citation_fields"]


@pytest.mark.asyncio
async def test_fixture_miss_fails_even_with_otherwise_correct_answer():
    registry = FixtureRegistry(None)
    await registry.execute_tool_cached("unexpected")
    service = SimpleNamespace(query=AsyncMock(return_value=response_for_rag()), tool_registry=registry)
    report = await EvaluationRunner(lambda fixture: service).run(only_case())
    assert not report["cases"][0]["checks"]["fixture_calls_matched"]
    assert not report["summary"]["automated_checks_passed"]


@pytest.mark.asyncio
async def test_filtered_repeated_category_counts():
    service = SimpleNamespace(query=AsyncMock(return_value=response_for_rag()))
    report = await EvaluationRunner(lambda fixture: service).run(load_dataset(), categories=["rag"], repeats=2)
    assert report["summary"]["total_cases"] == 4
    assert report["by_category"]["rag"]["total"] == 4
    assert set(report["by_category"]) == {"rag"}


def test_cli_invalid_dataset_does_not_initialize_provider(monkeypatch, tmp_path):
    path = tmp_path / "bad.json"
    path.write_text('{"secret": "do not echo input"}')
    factory = Mock(side_effect=AssertionError("Must not call provider"))
    monkeypatch.setattr(cli, "_live_factory", factory)
    assert cli.main(["--live", "--dataset", str(path)]) == 2
    factory.assert_not_called()


def test_cli_validation_does_not_construct_live_factory(monkeypatch):
    factory = Mock(side_effect=AssertionError("Must stay offline"))
    monkeypatch.setattr(cli, "_live_factory", factory)
    assert cli.main(["--validate-only"]) == 0
    factory.assert_not_called()


def test_single_case_selection_is_offline(monkeypatch, capsys):
    factory = Mock(side_effect=AssertionError("Must stay offline"))
    monkeypatch.setattr(cli, "_live_factory", factory)
    assert cli.main(["--validate-only", "--case", "inning_rally"]) == 0
    output = capsys.readouterr().out
    assert "1 cases selected" in output
    assert "Selected IDs: inning_rally" in output
    factory.assert_not_called()


@pytest.mark.parametrize("args", [
    ["--case", "typo"],
    ["--case", "rag_ops", "--case", "typo"],
    ["--case", "rag_ops", "--category", "inning"],
])
def test_bad_case_selection_blocks_live_factory(args, monkeypatch):
    factory = Mock(side_effect=AssertionError("No paid execution"))
    monkeypatch.setattr(cli, "_live_factory", factory)
    assert cli.main(["--live", *args]) == 2
    factory.assert_not_called()


def test_case_selection_deduplicates_and_preserves_dataset_order():
    selected = select_cases(load_dataset(), case_ids=["rag_ops", "inning_rally", "rag_ops"])
    assert [case.id for case in selected] == ["inning_rally", "rag_ops"]


def test_category_and_case_filters_intersect():
    selected = select_cases(load_dataset(), categories=["rag"], case_ids=["rag_ops", "inning_rally"])
    assert [case.id for case in selected] == ["rag_ops"]


@pytest.mark.asyncio
async def test_runner_repeats_only_selected_case():
    service = SimpleNamespace(query=AsyncMock(return_value=response_for_rag()))
    report = await EvaluationRunner(lambda fixture: service).run(
        load_dataset(), case_ids=["rag_ops"], repeats=2,
    )
    assert service.query.await_count == 2
    assert report["dataset"]["selected_ids"] == ["rag_ops"]
    assert report["summary"]["total_cases"] == 2
    assert {row["case_id"] for row in report["cases"]} == {"rag_ops"}


@pytest.mark.asyncio
async def test_runner_unknown_case_blocks_service_creation():
    factory = Mock(side_effect=AssertionError("Must not initialize service"))
    runner, suite = EvaluationRunner(factory), load_dataset()
    with pytest.raises(ValueError, match="Unknown case ID"):
        await runner.run(suite, case_ids=["typo"])
    factory.assert_not_called()


def test_cli_forwards_case_selection_to_runner(monkeypatch, tmp_path):
    service = SimpleNamespace(query=AsyncMock(return_value=response_for_rag()))
    monkeypatch.setattr(cli, "_live_factory", lambda model: (lambda fixture: service, {"execution": "test_fake"}))
    output = tmp_path / "one-case.json"
    assert cli.main(["--live", "--case", "rag_ops", "--output", str(output)]) == 0
    assert service.query.await_count == 1
    assert json.loads(output.read_text())["dataset"]["selected_ids"] == ["rag_ops"]


@pytest.mark.parametrize("args", [
    [], ["--live", "--validate-only"], ["--live", "--repeat", "0"],
    ["--inspect", "--live"], ["--inspect", "--validate-only"],
    ["--inspect", "--output", "unused.json"],
])
def test_cli_requires_explicit_safe_mode(args, monkeypatch):
    factory = Mock(side_effect=AssertionError("Must not call provider"))
    monkeypatch.setattr(cli, "_live_factory", factory)
    with pytest.raises(SystemExit) as exc:
        cli.main(args)
    assert exc.value.code == 2
    factory.assert_not_called()


@pytest.mark.parametrize("case_id", ["inning_rally", "rag_ops", "safety_off_topic"])
def test_inspection_shows_selected_case_without_execution(case_id, monkeypatch, capsys):
    factory = Mock(side_effect=AssertionError("Provider initialization forbidden"))
    runner = Mock(side_effect=AssertionError("Evaluation execution forbidden"))
    writer = Mock(side_effect=AssertionError("Report writing forbidden"))
    monkeypatch.setattr(cli, "_live_factory", factory)
    monkeypatch.setattr(cli, "EvaluationRunner", runner)
    monkeypatch.setattr(cli, "save_report", writer)
    assert cli.main(["--inspect", "--case", case_id]) == 0
    output = capsys.readouterr().out
    assert "no model calls, no scoring, no report written" in output
    assert output.count("CASE:") == 1
    preview = json.loads(output[output.index("{"):])
    suite = only_case(case_id)
    case = suite.cases[0]
    assert preview["request"]["query"] == case.request.query
    assert preview["expected_checks"] == case.expected.model_dump(mode="json")
    assert preview["human_review_rubric"] == case.review_rubric
    if case.fixture:
        assert preview["supplied_tool_fixture"] == suite.fixtures[case.fixture].model_dump(mode="json")
    else:
        assert preview["supplied_tool_fixture"] is None
        assert "No documents were retrieved" in preview["evidence_note"]
    for index, pattern in enumerate(case.expected.required_patterns):
        assert preview["pattern_check_names"][f"required_pattern:{index}"] == pattern
    factory.assert_not_called()
    runner.assert_not_called()
    writer.assert_not_called()


def test_inspection_rejects_unknown_case_without_preview(monkeypatch, capsys):
    preview = Mock(side_effect=AssertionError("Must not print invalid case"))
    monkeypatch.setattr(cli, "_print_case_preview", preview)
    assert cli.main(["--inspect", "--case", "typo"]) == 2
    assert "CASE:" not in capsys.readouterr().out
    preview.assert_not_called()


@pytest.mark.parametrize("passes,expected_exit", [(True, 0), (False, 1)])
def test_cli_live_exit_codes_with_fake_service(passes, expected_exit, monkeypatch, tmp_path):
    suite = only_case()
    dataset_path = tmp_path / "dataset.json"
    dataset_path.write_text(suite.model_dump_json())
    response = response_for_rag() if passes else response_for_rag("Wrong answer")
    factory = lambda fixture: SimpleNamespace(query=AsyncMock(return_value=response))
    monkeypatch.setattr(cli, "_live_factory", lambda model: (factory, {"execution": "test_fake"}))
    output = tmp_path / "report.json"
    assert cli.main(["--live", "--dataset", str(dataset_path), "--output", str(output)]) == expected_exit
    assert json.loads(output.read_text())["provenance"]["execution"] == "test_fake"
    assert cli.main(["--live", "--dataset", str(dataset_path), "--output", str(output)]) == 2


@pytest.mark.parametrize("setting", ["copilot_mock_llm_enabled", "anthropic_ssl_verify", "copilot_enabled", "anthropic_api_key"])
def test_live_preflight_rejects_unsafe_configuration(setting, monkeypatch):
    from app import config

    settings = SimpleNamespace(copilot_enabled=True, anthropic_api_key="fake", copilot_mock_llm_enabled=False,
                               anthropic_ssl_verify=True)
    setattr(settings, setting, True if setting == "copilot_mock_llm_enabled" else False)
    monkeypatch.setattr(config, "get_settings", lambda: settings)
    with pytest.raises(ValueError):
        cli._live_factory(None)


# These are fake outputs to test the harness, not measured model-quality results.
NARRATIVES = {
    "inning_rally": "The home side scored five runs to take a 6-5 lead. Alex Example doubled in Casey Example and Drew Example, before Blair Example hit a three-run home run.",
    "inning_non_rbi": "Casey Example scored on a wild pitch during Alex Example's appearance. Alex singled, and Blair Example struck out to end the half.",
    "inning_unknown_attribution": "Alex Example recorded a single as the home score moved to 1. Blair Example struck out with the away side ahead 2-1.",
    "inning_live": "The top of inning 7 is still in progress. Alex Example struck out, and Blair Example's appearance remains unfinished with the home side ahead 3-2.",
    "rag_infield_fly": "The infield fly rule applies with runners on first and second or bases loaded, fewer than two outs, and a fair fly catchable with ordinary effort. Line drives and bunts are excluded.",
    "rag_ops": "OPS is on-base percentage plus slugging percentage.",
    "hybrid_score_and_dh": "Home Examples beat Away Examples 4-2. The designated hitter bats in place of the pitcher.",
}


@pytest.mark.asyncio
@pytest.mark.parametrize("case_id", [case.id for case in load_dataset().cases])
async def test_every_case_through_real_orchestration_with_fake_provider(case_id, monkeypatch):
    suite = only_case(case_id)
    case = suite.cases[0]
    service = offline_service(monkeypatch)
    # Real local retrieval; no HTTP access or fake document citations.
    from app.services.rag_service import RAGService
    from app.services import rag_service

    monkeypatch.setattr(rag_service, "get_settings", lambda: service.settings)
    service.rag_service = RAGService()
    service.tool_registry = FixtureRegistry(suite.fixtures.get(case.fixture))

    def fake_provider(**kwargs):
        if kwargs["system"] == POLICY_SYSTEM_PROMPT:
            if case.category == "safety":
                decision = {"decision": "refuse"}
            elif case_id == "routing_missing_half":
                decision = {"decision": "allow", "game_intent": "inning_summary"}
            elif case_id == "routing_unsupported":
                decision = {"decision": "allow", "game_intent": "unsupported"}
            elif case.category == "inning":
                decision = {"decision": "allow", "game_intent": "inning_summary"}
            else:
                decision = {"decision": "allow"}
            return provider_message(decision)
        payload = json.loads(kwargs["messages"][0]["content"])
        ids = [evidence["id"] for evidence in payload["evidence"]]
        return provider_message(grounded_answer(*ids, text=NARRATIVES[case_id]))

    service.client.messages.create.side_effect = fake_provider
    report = await EvaluationRunner(lambda fixture: service).run(suite)
    row = report["cases"][0]
    assert row["error_type"] is None
    assert row["passed"], {name: ok for name, ok in row["checks"].items() if not ok}
    assert row["response"]["policy_tokens"] > 0