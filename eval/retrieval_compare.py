"""Personal-machine lexical/semantic/RRF comparison; --inspect never loads a model."""

import argparse
import json
import math
import platform
import time
from dataclasses import replace
from pathlib import Path
from typing import Protocol

from app.services.rag_service import CorpusChunk, RAGService, RetrievalResult
from eval.local_embeddings import MODEL_ID, LocalEncoder, file_hash
from eval.retrieval import (
    DATASET_PATH, PassageDataset, build_retriever, load_dataset,
    run_baseline, validate_labels,
)
from eval.runner import fingerprint, save_report

CANDIDATE_DEPTH = 20
RRF_CONSTANT = 60


class Encoder(Protocol):
    """Text-to-vector interface; comparison validates and normalizes every vector."""

    dimension: int

    def encode(self, texts: list[str]) -> list[list[float]]: ...


def normalized_vectors(vectors: list[list[float]], count: int, dimension: int) -> list[list[float]]:
    if dimension < 1 or len(vectors) != count:
        raise ValueError("Embedding shape mismatch")
    normalized = []
    for vector in vectors:
        if len(vector) != dimension or not all(math.isfinite(value) for value in vector):
            raise ValueError("Embedding dimension or values invalid")
        norm = math.hypot(*vector)
        if norm == 0 or not math.isfinite(norm):
            raise ValueError("Embedding norm invalid")
        normalized.append([value / norm for value in vector])
    return normalized


def as_hit(chunk: CorpusChunk, score: float) -> RetrievalResult:
    return RetrievalResult(
        chunk_id=chunk.chunk_id, source_id=chunk.source_id, title=chunk.title,
        url=chunk.url, section=chunk.section, snippet=" ".join(chunk.text.split())[:200],
        score=score, text=chunk.text,
    )


def fuse_rankings(lexical: list[RetrievalResult], semantic: list[RetrievalResult],
                  top_k: int) -> list[RetrievalResult]:
    """Equal-weight reciprocal rank fusion; raw cosine scales are not added."""
    scores: dict[str, float] = {}
    passages: dict[str, RetrievalResult] = {}
    for ranking in (lexical, semantic):
        seen = set()
        for rank, hit in enumerate(ranking, 1):
            if hit.chunk_id in seen:
                continue
            seen.add(hit.chunk_id)
            scores[hit.chunk_id] = scores.get(hit.chunk_id, 0.0) + 1 / (RRF_CONSTANT + rank)
            passages[hit.chunk_id] = hit
    ordered = sorted(scores, key=lambda key: (-scores[key], key))
    return [replace(passages[key], score=scores[key]) for key in ordered[:top_k]]


class VectorRetriever:
    """Exact in-memory cosine; same passages, labels, and top-k as lexical baseline."""

    def __init__(self, lexical: RAGService, encoder: Encoder, vectors: list[list[float]],
                 *, hybrid: bool = False, min_score: float | None = None):
        self.lexical = lexical
        self.encoder = encoder
        self.vectors = vectors
        self.hybrid = hybrid
        self.min_score = min_score
        self.top_k = lexical.top_k
        self.chunk_size = lexical.chunk_size
        self._chunks = lexical._chunks
        self.query_cache: dict = {}

    def ensure_ingested(self) -> None:
        # Both adapters use precisely the already-ingested lexical snapshot.
        pass

    def retrieve(self, query: str) -> list[RetrievalResult]:
        qvec = normalized_vectors(self.encoder.encode([query]), 1, self.encoder.dimension)[0]
        candidates = []
        for chunk, vector in zip(self._chunks, self.vectors, strict=True):
            score = max(-1.0, min(1.0, sum(a * b for a, b in zip(qvec, vector, strict=True))))
            if self.min_score is None or score >= self.min_score:
                candidates.append(as_hit(chunk, score))
        candidates.sort(key=lambda hit: (-hit.score, hit.chunk_id))
        if not self.hybrid:
            return candidates[:self.top_k]
        self.lexical.query_cache.clear()
        lexical_hits = self.lexical.retrieve(query, top_k=CANDIDATE_DEPTH)
        return fuse_rankings(lexical_hits, candidates[:CANDIDATE_DEPTH], self.top_k)


def rank_changes(baseline: dict, candidate: dict) -> dict:
    """Preserve case-level gains/losses; do not select a winner from aggregate alone."""
    changes: dict[str, list[str]] = {"improved": [], "regressed": [], "unchanged": [], "errors": []}
    for before, after in zip(baseline["results"], candidate["results"], strict=True):
        if before["id"] != after["id"]:
            raise ValueError("Comparison case mismatch")
        if before["error_type"] or after["error_type"]:
            changes["errors"].append(before["id"])
            continue
        if before["category"] == "unsupported":
            continue
        old = before["first_relevant_rank"] or math.inf
        new = after["first_relevant_rank"] or math.inf
        key = "unchanged"
        if new < old:
            key = "improved"
        elif new > old:
            key = "regressed"
        changes[key].append(before["id"])
    return changes


def run_comparison(dataset: PassageDataset, lexical: RAGService, encoder: Encoder,
                   model_provenance: dict, *, semantic_min_score: float | None = None) -> dict:
    if semantic_min_score is not None and (
        not math.isfinite(semantic_min_score) or not -1 <= semantic_min_score <= 1
    ):
        raise ValueError("Semantic cutoff must be finite and between -1 and 1")
    validate_labels(dataset, lexical)
    started = time.perf_counter()
    vectors = normalized_vectors(
        encoder.encode([chunk.text for chunk in lexical._chunks]),
        len(lexical._chunks), encoder.dimension,
    )
    indexing_ms = (time.perf_counter() - started) * 1000
    methods = {"lexical": run_baseline(dataset, lexical)}
    # Diagnostic control: don't credit embeddings for gains that merely removing
    # the lexical threshold would also produce. Never mutate the real baseline.
    rank_only = build_retriever()
    rank_only._chunks = lexical._chunks
    rank_only._ingested = True
    rank_only.top_k, rank_only.chunk_size = lexical.top_k, lexical.chunk_size
    rank_only.min_score = -1.0
    methods["lexical_rank_only"] = run_baseline(dataset, rank_only)
    for method in ("semantic", "hybrid"):
        retriever = VectorRetriever(lexical, encoder, vectors, hybrid=method == "hybrid",
                                    min_score=semantic_min_score)
        result = run_baseline(dataset, retriever)
        result["execution"] = f"local_{method}_retrieval_only"
        result["settings"].update(
            semantic_min_score=semantic_min_score,
            score_type="rrf" if method == "hybrid" else "cosine",
        )
        if method == "hybrid":
            # A semantic candidate cutoff is not a cutoff on the fused RRF score.
            result["settings"]["min_score"] = None
            result["settings"].update(
                candidate_depth=CANDIDATE_DEPTH, rrf_constant=RRF_CONSTANT,
                lexical_candidate_min_score=lexical.min_score,
            )
        methods[method] = result
    baseline = methods["lexical"]
    return {
        "report_schema_version": 1, "execution": "personal_machine_local_retrieval_comparison",
        "generated_at": baseline["generated_at"],
        "dataset_sha256": baseline["dataset_sha256"], "corpus_sha256": baseline["corpus_sha256"],
        "model": model_provenance, "document_embedding_ms": indexing_ms,
        "runtime": {"python": platform.python_version(), "os": platform.system(), "machine": platform.machine()},
        "experiment_source_sha256": fingerprint({
            name: file_hash(Path(__file__).with_name(name))
            for name in ("retrieval.py", "retrieval_compare.py", "local_embeddings.py")
        }),
        "review": {"status": "pending", "dataset_role": "development_not_held_out",
                   "answer_generation_evaluated": False, "abstention_evaluated": False},
        "methods": methods,
        "changes_vs_lexical": {name: rank_changes(baseline, result)
                               for name, result in methods.items() if name != "lexical"},
        "ranking_only_warning": (
            "Semantic cutoff is uncalibrated; without a cutoff every query retrieves nearest passages. "
            "Nonempty retrieval does not mean the corpus supports an answer."
        ),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--inspect", action="store_true", help="Validate labels and print plan; no model import")
    mode.add_argument("--run-local", action="store_true", help="Execute ONLY on the approved personal machine")
    parser.add_argument("--approve-personal-machine-run", action="store_true")
    parser.add_argument("--dataset", type=Path, default=DATASET_PATH)
    parser.add_argument("--model-dir", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--semantic-min-score", type=float, default=None)
    args = parser.parse_args(argv)
    try:
        if args.inspect and any((args.model_dir, args.output, args.approve_personal_machine_run,
                                 args.semantic_min_score is not None)):
            raise ValueError("Inspection accepts only the dataset option")
        if args.run_local and not (args.approve_personal_machine_run and args.model_dir and args.output):
            raise ValueError("Explicit approval, model directory, and new output path required")
        if args.output is not None and args.output.exists():
            raise FileExistsError
        if args.semantic_min_score is not None and (
            not math.isfinite(args.semantic_min_score) or not -1 <= args.semantic_min_score <= 1
        ):
            raise ValueError("Invalid semantic cutoff")
        dataset = load_dataset(args.dataset)
        lexical = build_retriever()
        validate_labels(dataset, lexical)
        if args.inspect:
            print(json.dumps({
                "status": "inspection_only_no_model_loaded", "candidate_model": MODEL_ID,
                "revision": "required_at_personal_machine_download",
                "cases": len(dataset.cases), "passages": len(lexical._chunks),
                "dataset_sha256": fingerprint(dataset.model_dump()),
                "methods": ["lexical", "lexical_rank_only", "semantic", "hybrid"],
                "top_k": lexical.top_k, "candidate_depth": CANDIDATE_DEPTH,
                "rrf_constant": RRF_CONSTANT, "held_out_review": "pending",
            }, indent=2))
            return 0
        started = time.perf_counter()
        encoder = LocalEncoder(args.model_dir)
        model_load_ms = (time.perf_counter() - started) * 1000
        # Fail on corpus truncation before any model inference or query scoring.
        lengths = encoder.check_lengths([chunk.text for chunk in lexical._chunks])
        encoder.check_lengths([case.query for case in dataset.cases])
        report = run_comparison(dataset, lexical, encoder, encoder.provenance(),
                                semantic_min_score=args.semantic_min_score)
        report.update(model_load_ms=model_load_ms, longest_passage_tokens=max(lengths))
        save_report(report, args.output)
    except Exception as exc:
        print(f"Retrieval comparison failed ({type(exc).__name__}). See eval/LOCAL_RETRIEVAL.md.")
        return 2
    print(json.dumps({name: result["summary"] for name, result in report["methods"].items()}, indent=2))
    print(json.dumps(report["changes_vs_lexical"], indent=2))
    return 1 if any(result["summary"]["errors"] for result in report["methods"].values()) else 0


if __name__ == "__main__":
    raise SystemExit(main())