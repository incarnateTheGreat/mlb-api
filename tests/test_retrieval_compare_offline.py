"""Synthetic-vector tests only: no real embedding import, model, or network."""

import importlib
import json
import math
import socket
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from eval import local_embeddings as local
from eval import retrieval_compare as compare
from eval.retrieval import build_retriever, load_dataset, run_baseline, supports
from tests.test_copilot_service import offline_service

REVISION = "a" * 40  # Synthetic fixture identity, never an actual download revision.


@pytest.fixture(autouse=True)
def block_real_models_and_network(monkeypatch):
    offline_service(monkeypatch)
    monkeypatch.setattr(socket.socket, "connect", Mock(side_effect=AssertionError("Network forbidden")))
    original = importlib.import_module

    def guarded_import(name, *args, **kwargs):
        if name.split(".")[0] in {"sentence_transformers", "huggingface_hub", "torch", "transformers"}:
            raise AssertionError("Real embedding libraries forbidden")
        return original(name, *args, **kwargs)

    monkeypatch.setattr(importlib, "import_module", guarded_import)


@pytest.fixture
def rag():
    retriever = build_retriever()
    retriever.ensure_ingested()
    return retriever


def write_fake_snapshot(directory):
    directory.mkdir(parents=True, exist_ok=True)
    for name in local.MODEL_FILES:
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("synthetic test artifact", encoding="utf-8")
    (directory / "modules.json").write_text(json.dumps([
        {"type": "sentence_transformers.models.Transformer", "path": ""},
        {"type": "sentence_transformers.models.Pooling", "path": "1_Pooling"},
        {"type": "sentence_transformers.models.Normalize", "path": "2_Normalize"},
    ]), encoding="utf-8")
    manifest = {
        "schema_version": 1, "model_id": local.MODEL_ID, "revision": REVISION,
        "license_metadata": "apache-2.0",
        "files": {name: local.file_hash(directory / name) for name in local.MODEL_FILES},
    }
    (directory / local.MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")
    return manifest


@pytest.mark.parametrize("revision", ["main", "v1", "a" * 39, "A" * 40, "g" * 40, "../model"])
def test_revision_must_be_immutable_sha(revision):
    with pytest.raises(ValueError):
        local.validate_revision(revision)


def test_download_requires_approval_before_import(tmp_path):
    with pytest.raises(PermissionError):
        local.download_model(tmp_path / "model", REVISION)
    assert not (tmp_path / "model").exists()


def test_download_refuses_existing_directory(tmp_path):
    with pytest.raises(FileExistsError):
        local.download_model(tmp_path, REVISION, approved=True)


def test_download_uses_only_pinned_reviewed_artifacts(tmp_path, monkeypatch):
    destination = tmp_path / "model"

    def snapshot(**kwargs):
        assert kwargs["revision"] == REVISION
        assert kwargs["repo_id"] == local.MODEL_ID
        assert kwargs["token"] is False
        assert set(kwargs["allow_patterns"]) == set(local.MODEL_FILES)
        write_fake_snapshot(destination)
        (destination / local.MANIFEST).unlink()  # Real downloader creates this afterward.

    hub = SimpleNamespace(
        model_info=Mock(return_value=SimpleNamespace(
            sha=REVISION, card_data={"license": "apache-2.0"},
            siblings=[SimpleNamespace(rfilename=name) for name in local.MODEL_FILES],
        )), snapshot_download=Mock(side_effect=snapshot),
    )
    monkeypatch.setattr(importlib, "import_module", lambda name: hub)
    result = local.download_model(destination, REVISION, approved=True)
    assert result == local.verify_model(destination)
    hub.model_info.assert_called_once_with(local.MODEL_ID, revision=REVISION, token=False)


@pytest.mark.parametrize("sha,license_name,files", [
    ("b" * 40, "apache-2.0", local.MODEL_FILES),
    (REVISION, "unknown", local.MODEL_FILES),
    (REVISION, "apache-2.0", ("config.json",)),
])
def test_download_rejects_unreviewed_metadata_before_weights(tmp_path, monkeypatch, sha, license_name, files):
    hub = SimpleNamespace(
        model_info=Mock(return_value=SimpleNamespace(
            sha=sha, card_data={"license": license_name},
            siblings=[SimpleNamespace(rfilename=name) for name in files],
        )), snapshot_download=Mock(),
    )
    monkeypatch.setattr(importlib, "import_module", lambda name: hub)
    with pytest.raises(ValueError):
        local.download_model(tmp_path / "model", REVISION, approved=True)
    hub.snapshot_download.assert_not_called()
    assert not (tmp_path / "model").exists()


@pytest.mark.parametrize("mutation", ["changed", "extra", "missing", "traversal", "module"])
def test_snapshot_validation_rejects_changed_or_unexpected_files(tmp_path, mutation):
    manifest = write_fake_snapshot(tmp_path)
    if mutation == "changed":
        (tmp_path / "model.safetensors").write_text("changed", encoding="utf-8")
    elif mutation == "extra":
        (tmp_path / "model.py").write_text("raise AssertionError()", encoding="utf-8")
    elif mutation == "missing":
        (tmp_path / "tokenizer.json").unlink()
    elif mutation == "traversal":
        manifest["files"]["../outside"] = "fake"
        (tmp_path / local.MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")
    else:
        path = tmp_path / "modules.json"
        path.write_text('[{"type":"untrusted.Code","path":""}]', encoding="utf-8")
        manifest["files"]["modules.json"] = local.file_hash(path)
        (tmp_path / local.MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises((ValueError, FileNotFoundError)):
        local.LocalEncoder(tmp_path)


def fake_model():
    return SimpleNamespace(
        eval=Mock(), max_seq_length=256,
        get_sentence_embedding_dimension=Mock(return_value=384),
        tokenizer=Mock(return_value={"input_ids": [[1, 2, 3]]}),
        encode=Mock(return_value=SimpleNamespace(tolist=lambda: [[1.0] + [0.0] * 383])),
    )


def test_local_loader_is_offline_safetensors_only_and_no_implicit_token(tmp_path, monkeypatch):
    import os

    write_fake_snapshot(tmp_path)
    model = fake_model()
    constructor = Mock(return_value=model)

    def fake_import(name):
        assert name == "sentence_transformers"
        assert os.environ["HF_HUB_OFFLINE"] == "1"
        assert os.environ["TRANSFORMERS_OFFLINE"] == "1"
        assert os.environ["HF_HUB_DISABLE_TELEMETRY"] == "1"
        return SimpleNamespace(SentenceTransformer=constructor)

    monkeypatch.setattr(importlib, "import_module", fake_import)
    encoder = local.LocalEncoder(tmp_path)
    assert len(encoder.encode(["Example"])[0]) == 384
    constructor.assert_called_once_with(
        str(tmp_path.resolve()), device="cpu", local_files_only=True,
        trust_remote_code=False, token=False, model_kwargs={"use_safetensors": True},
    )
    model.tokenizer.assert_called_once_with(["Example"], add_special_tokens=True, truncation=False, padding=False)
    assert model.encode.call_args.kwargs["prompt"] == ""
    assert model.encode.call_args.kwargs["normalize_embeddings"] is True
    model.eval.assert_called_once()


def test_overlong_text_fails_before_encoding(tmp_path, monkeypatch):
    write_fake_snapshot(tmp_path)
    model = fake_model()
    model.tokenizer.return_value = {"input_ids": [list(range(257))]}
    monkeypatch.setattr(importlib, "import_module", lambda name: SimpleNamespace(SentenceTransformer=lambda *a, **k: model))
    encoder = local.LocalEncoder(tmp_path)
    with pytest.raises(local.InputTooLongError):
        encoder.encode(["Too long"])
    model.encode.assert_not_called()


@pytest.mark.parametrize("vectors,count,dimension", [
    ([], 1, 2), ([[1]], 1, 2), ([[0, 0]], 1, 2),
    ([[math.nan, 1]], 1, 2), ([[math.inf, 1]], 1, 2), ([[1, 0]], 1, 0),
])
def test_invalid_vectors_fail_closed(vectors, count, dimension):
    with pytest.raises(ValueError):
        compare.normalized_vectors(vectors, count, dimension)


def test_cosine_normalization():
    assert compare.normalized_vectors([[3.0, 4.0]], 1, 2) == [[0.6, 0.8]]


def test_rrf_uses_ranks_deduplicates_and_keeps_evidence(rag):
    first, second, third = [compare.as_hit(chunk, score) for chunk, score in zip(rag._chunks, (0.9, 0.1, 0.3))]
    result = compare.fuse_rankings([first, second], [third, second], top_k=3)
    assert result[0].chunk_id == second.chunk_id
    assert result[0].score == pytest.approx(2 / 62)
    assert result[0].url == second.url
    assert result[0].text == second.text
    assert len({hit.chunk_id for hit in result}) == 3
    assert compare.fuse_rankings([first, first], [], 4)[0].score == pytest.approx(1 / 61)
    assert [hit.chunk_id for hit in result[1:]] == sorted([first.chunk_id, third.chunk_id])


def test_semantic_scores_threshold_and_ties(rag):
    rag._chunks = rag._chunks[:2]
    encoder = SimpleNamespace(dimension=2, encode=lambda texts: [[2.0, 0.0]])
    vectors = [[1.0, 0.0], [0.0, 1.0]]
    retriever = compare.VectorRetriever(rag, encoder, vectors)
    assert [hit.score for hit in retriever.retrieve("query")] == [1.0, 0.0]
    retriever.min_score = 0.5
    assert len(retriever.retrieve("query")) == 1
    retriever.vectors = [[1.0, 0.0], [1.0, 0.0]]
    assert [hit.chunk_id for hit in retriever.retrieve("query")] == sorted(chunk.chunk_id for chunk in rag._chunks)


class SyntheticEncoder:
    """One-hot labels exercise ranking mechanics, NOT semantic model quality."""

    def __init__(self, rag, dataset, fail_query=None):
        self.dimension = len(rag._chunks)
        self.indices = {chunk.text: i for i, chunk in enumerate(rag._chunks)}
        self.indices.update({case.query: next((i for i, chunk in enumerate(rag._chunks)
                                              if supports(case, chunk)), 0) for case in dataset.cases})
        self.fail_query = fail_query
        self.calls = []

    def encode(self, texts):
        self.calls.append(list(texts))
        if texts == [self.fail_query]:
            raise RuntimeError("private-model-error")
        return [[float(i == self.indices[text]) for i in range(self.dimension)] for text in texts]


def test_comparison_uses_identical_corpus_and_current_baseline(rag):
    dataset = load_dataset()
    encoder = SyntheticEncoder(rag, dataset)
    baseline = run_baseline(dataset, rag)
    report = compare.run_comparison(dataset, rag, encoder, {"kind": "synthetic_test_vectors"})
    assert report["methods"]["lexical"]["summary"] == baseline["summary"]
    assert set(report["methods"]) == {"lexical", "lexical_rank_only", "semantic", "hybrid"}
    assert all(result["corpus_sha256"] == baseline["corpus_sha256"] for result in report["methods"].values())
    assert all(result["dataset_sha256"] == baseline["dataset_sha256"] for result in report["methods"].values())
    assert encoder.calls[0] == [chunk.text for chunk in rag._chunks]
    assert len(encoder.calls) == 1 + 2 * len(dataset.cases)
    assert rag.min_score == 0.18
    assert report["methods"]["semantic"]["settings"]["min_score"] is None
    assert report["methods"]["hybrid"]["settings"]["score_type"] == "rrf"
    assert report["review"]["answer_generation_evaluated"] is False
    assert report["model"]["kind"] == "synthetic_test_vectors"


def test_model_query_errors_count_without_lexical_fallback(rag):
    dataset = load_dataset()
    encoder = SyntheticEncoder(rag, dataset, fail_query=dataset.cases[0].query)
    report = compare.run_comparison(dataset, rag, encoder, {"kind": "synthetic_test_vectors"})
    for method in ("semantic", "hybrid"):
        assert report["methods"][method]["summary"]["errors"] == 1
        assert report["methods"][method]["summary"]["supported"] == 20
        assert report["methods"][method]["results"][0]["hits"] == []
        assert dataset.cases[0].id in report["changes_vs_lexical"][method]["errors"]
    assert "private-model-error" not in json.dumps(report)


def test_rank_changes_include_gains_and_regressions():
    baseline = {"results": [
        {"id": str(i), "category": "direct", "error_type": None, "first_relevant_rank": rank}
        for i, rank in enumerate([None, 1, 2])
    ]}
    candidate = {"results": [dict(row, first_relevant_rank=rank)
                             for row, rank in zip(baseline["results"], [2, None, 2])]}
    assert compare.rank_changes(baseline, candidate) == {
        "improved": ["0"], "regressed": ["1"], "unchanged": ["2"], "errors": [],
    }


def test_inspection_never_imports_optional_dependencies(capsys):
    assert compare.main(["--inspect"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["cases"] == 24
    assert plan["status"] == "inspection_only_no_model_loaded"


@pytest.mark.parametrize("args", [
    ["--run-local"],
    ["--run-local", "--model-dir", "not-here", "--output", "not-here.json"],
    ["--inspect", "--output", "not-here.json"],
    ["--inspect", "--semantic-min-score", "nan"],
    ["--run-local", "--approve-personal-machine-run", "--model-dir", "not-here", "--output", "not-here.json", "--semantic-min-score", "2"],
])
def test_cli_preflight_rejects_invalid_modes_before_model_import(args, monkeypatch, capsys):
    loader = Mock(side_effect=AssertionError("Model loading forbidden"))
    monkeypatch.setattr(compare, "LocalEncoder", loader)
    assert compare.main(args) == 2
    loader.assert_not_called()
    assert "ValueError" in capsys.readouterr().out


def test_stale_dataset_fails_before_model_load(tmp_path, monkeypatch):
    raw = load_dataset().model_dump()
    raw["cases"][0]["phrases"] = ["absent label"]
    dataset = tmp_path / "cases.json"
    dataset.write_text(json.dumps(raw), encoding="utf-8")
    loader = Mock()
    monkeypatch.setattr(compare, "LocalEncoder", loader)
    assert compare.main(["--run-local", "--approve-personal-machine-run", "--model-dir", str(tmp_path),
                         "--output", str(tmp_path / "out.json"), "--dataset", str(dataset)]) == 2
    loader.assert_not_called()


def test_approved_cli_with_fake_encoder_writes_report_and_refuses_overwrite(rag, tmp_path, monkeypatch):
    encoder = SyntheticEncoder(rag, load_dataset())
    encoder.check_lengths = lambda texts: [12] * len(texts)
    encoder.provenance = lambda: {"kind": "synthetic_test_vectors"}
    loader = Mock(return_value=encoder)
    monkeypatch.setattr(compare, "LocalEncoder", loader)
    path = tmp_path / "comparison.json"
    args = ["--run-local", "--approve-personal-machine-run", "--model-dir", str(tmp_path), "--output", str(path)]
    assert compare.main(args) == 0
    saved = path.read_bytes()
    assert json.loads(saved)["model"]["kind"] == "synthetic_test_vectors"
    assert compare.main(args) == 2
    assert path.read_bytes() == saved
    loader.assert_called_once()