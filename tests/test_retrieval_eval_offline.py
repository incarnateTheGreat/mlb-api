"""The retrieval baseline runs no providers, model downloads, or database calls."""

import json
import socket
from dataclasses import replace

import pytest
from pydantic import ValidationError

from eval import retrieval
from tests.test_copilot_service import offline_service


@pytest.fixture
def rag(monkeypatch):
    offline_service(monkeypatch)  # Blocks real provider construction and HTTP transports.

    def no_network(*args, **kwargs):
        raise AssertionError("Network forbidden")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setenv("RAG_TOP_K", "99")
    monkeypatch.setenv("RAG_MIN_SCORE", "0.99")
    monkeypatch.setenv("DATABASE_URL", "invalid-not-a-database")
    return retrieval.build_retriever()


def test_baseline_is_offline_and_settings_are_pinned(rag):
    report = retrieval.run_baseline(retrieval.load_dataset(), rag)
    assert report["settings"] == {"top_k": 4, "min_score": 0.18, "chunk_size_chars": 700}
    assert report["summary"]["total"] == 24
    assert report["summary"]["supported"] == 20
    assert report["summary"]["unsupported"] == 4
    assert report["summary"]["errors"] == 0
    assert report["review"]["status"] == "pending"
    assert report["review"]["dataset_role"] == "development_not_held_out"
    assert len(report["corpus_sha256"]) == len(report["dataset_sha256"]) == 64
    assert len(report["retriever_sha256"]) == 64
    # Do not require 100% retrieval success: misses are baseline observations.
    assert all(len(row["hits"]) <= 4 for row in report["results"])


def test_baseline_records_plus_suffix_tokenization_limit(rag):
    # Known lexical limitation, not evidence that OPS and OPS+ are equivalent.
    assert rag._vectorize("OPS") == rag._vectorize("OPS+")


@pytest.mark.parametrize("changes", [
    {"section": None}, {"phrases": []}, {"phrases": [" "]},
    {"url_suffix": None}, {"category": "unsupported"}, {"unexpected": True},
])
def test_invalid_supported_labels_are_rejected(changes):
    raw = retrieval.load_dataset().cases[0].model_dump()
    raw.update(changes)
    with pytest.raises(ValidationError):
        retrieval.PassageCase.model_validate(raw)


def test_duplicate_ids_and_no_supported_cases_are_rejected():
    raw = retrieval.load_dataset().model_dump()
    raw["cases"].append(raw["cases"][0])
    with pytest.raises(ValidationError):
        retrieval.PassageDataset.model_validate(raw)
    raw["cases"] = [case for case in raw["cases"] if case["category"] == "unsupported"]
    with pytest.raises(ValidationError):
        retrieval.PassageDataset.model_validate(raw)


def test_support_requires_section_source_all_phrases_and_citation(rag):
    case = retrieval.load_dataset().cases[1]
    rag.ensure_ingested()
    passage = next(chunk for chunk in rag._chunks if retrieval.supports(case, chunk))
    for changed in [
        replace(passage, source_id="other"),
        replace(passage, section="different section"),
        replace(passage, url="https://www.mlb.com/glossary"),
        replace(passage, text=case.phrases[0]),
    ]:
        assert not retrieval.supports(case, changed)


def test_metrics_keep_misses_and_errors_in_denominator():
    rows = [
        {"category": "direct", "first_relevant_rank": 1, "error_type": None, "hits": [1]},
        {"category": "direct", "first_relevant_rank": 2, "error_type": None, "hits": [1, 2]},
        {"category": "paraphrase", "first_relevant_rank": None, "error_type": None, "hits": [1]},
        {"category": "direct", "first_relevant_rank": None, "error_type": "RuntimeError", "hits": []},
        {"category": "unsupported", "first_relevant_rank": None, "error_type": None, "hits": [1]},
    ]
    summary = retrieval.summarize(rows)
    assert summary["hit_rate_at_k"] == 0.5
    assert summary["mrr_at_k"] == 0.375
    assert summary["errors"] == 1
    assert summary["unsupported_with_hits"] == 1
    assert retrieval.summarize(rows[-1:])["hit_rate_at_k"] is None


def test_stale_passage_label_fails_before_queries(rag, monkeypatch):
    dataset = retrieval.load_dataset()
    dataset.cases[0].phrases = ["absent evidence marker"]
    monkeypatch.setattr(rag, "retrieve", lambda query: pytest.fail("Should not query stale labels"))
    with pytest.raises(ValueError, match="Expected passage is absent"):
        retrieval.run_baseline(dataset, rag)


def test_errors_are_sanitized_and_remaining_queries_run(rag, monkeypatch):
    dataset = retrieval.load_dataset()
    original = rag.retrieve

    def sometimes_fails(query):
        if query == dataset.cases[0].query:
            raise RuntimeError("private-error-detail")
        return original(query)

    monkeypatch.setattr(rag, "retrieve", sometimes_fails)
    report = retrieval.run_baseline(dataset, rag)
    assert report["summary"]["total"] == 24
    assert report["summary"]["errors"] == 1
    assert report["results"][0]["first_relevant_rank"] is None
    assert report["results"][1]["hits"]
    assert "private-error-detail" not in json.dumps(report)


def test_cli_writes_new_report_and_refuses_overwrite(rag, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(retrieval, "build_retriever", lambda: rag)
    path = tmp_path / "report.json"
    assert retrieval.main(["--output", str(path)]) == 0
    saved = path.read_bytes()
    assert json.loads(saved)["execution"] == "offline_lexical_retrieval_only"
    assert retrieval.main(["--output", str(path)]) == 2
    assert path.read_bytes() == saved
    assert "FileExistsError" in capsys.readouterr().out


def test_cli_errors_do_not_leak_details(monkeypatch, capsys):
    def invalid_dataset():
        raise ValueError("private-input-detail")

    monkeypatch.setattr(retrieval, "load_dataset", invalid_dataset)
    assert retrieval.main([]) == 2
    output = capsys.readouterr().out
    assert "ValueError" in output
    assert "private-input-detail" not in output