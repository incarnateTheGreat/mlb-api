"""Offline passage-ranking baseline, not answer generation or a semantic judge."""

import argparse
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Literal, Protocol
from unittest.mock import patch

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.services.rag_service import CorpusChunk, RAGService, RetrievalResult
from eval.runner import fingerprint, save_report


DATASET_PATH = Path(__file__).parent / "datasets" / "retrieval_stats_v1.json"
BASELINE_SETTINGS = {"rag_top_k": 4, "rag_min_score": 0.18, "rag_chunk_size_chars": 700}


class PassageRetriever(Protocol):
    """Shared grading surface for experiment adapters, never application imports."""

    top_k: int
    min_score: float | None
    chunk_size: int
    _chunks: list[CorpusChunk]

    @property
    def query_cache(self): ...

    def ensure_ingested(self) -> None: ...

    def retrieve(self, query: str) -> list[RetrievalResult]: ...


class PassageCase(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)

    id: str = Field(min_length=1)
    category: Literal["direct", "distinction", "paraphrase", "unsupported"]
    query: str = Field(min_length=1)
    section: str | None = Field(default=None, min_length=1)
    phrases: list[str] = Field(default_factory=list)
    url_suffix: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def coherent_expectation(self):
        if self.category == "unsupported":
            if self.section is not None or self.phrases or self.url_suffix is not None:
                raise ValueError("Unsupported cases cannot label a supporting passage")
        elif not self.section or not self.url_suffix or not self.phrases or any(
            not phrase.strip() for phrase in self.phrases
        ):
            raise ValueError("Supported cases require a section, phrases, and citation suffix")
        return self


class PassageDataset(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    version: str = Field(min_length=1)
    cases: list[PassageCase] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_cases(self):
        if len({case.id for case in self.cases}) != len(self.cases):
            raise ValueError("Case IDs must be unique")
        if not any(case.category != "unsupported" for case in self.cases):
            raise ValueError("At least one supported case is required")
        return self


def load_dataset(path: Path = DATASET_PATH) -> PassageDataset:
    return PassageDataset.model_validate_json(path.read_text(encoding="utf-8"))


def build_retriever() -> RAGService:
    # Do not load .env, credentials, provider clients, or database configuration.
    # Patch only the constructor's settings dependency, never retrieval behavior.
    with patch("app.services.rag_service.get_settings", return_value=SimpleNamespace(**BASELINE_SETTINGS)):
        return RAGService()


def supports(case: PassageCase, passage) -> bool:
    """Exact editorial label + intact phrases + citation; not semantic entailment."""
    return (
        case.category != "unsupported"
        and case.url_suffix is not None
        and passage.source_id == "stats_sabermetrics"
        and passage.section.split(" > ")[-1] == case.section
        and all(phrase in passage.text for phrase in case.phrases)
        and passage.url.endswith("/" + case.url_suffix)
    )


def summarize(rows: list[dict]) -> dict:
    supported = [row for row in rows if row["category"] != "unsupported"]
    unsupported = [row for row in rows if row["category"] == "unsupported"]
    ranks = [row["first_relevant_rank"] for row in supported]
    count = len(supported)
    return {
        "total": len(rows), "supported": count,
        "hits": sum(rank is not None for rank in ranks),
        "hit_rate_at_k": sum(rank is not None for rank in ranks) / count if count else None,
        "mrr_at_k": sum(1 / rank for rank in ranks if rank is not None) / count if count else None,
        "errors": sum(row["error_type"] is not None for row in rows),
        "unsupported": len(unsupported),
        # A definition retrieved for a live-stat question isn't an answer. This is
        # diagnostic overlap, not a measured hallucination or abstention rate.
        "unsupported_with_hits": sum(bool(row["hits"]) for row in unsupported),
    }


def validate_labels(dataset: PassageDataset, rag: PassageRetriever) -> None:
    rag.ensure_ingested()
    for case in dataset.cases:
        if case.category != "unsupported" and not any(supports(case, chunk) for chunk in rag._chunks):
            raise ValueError("Expected passage is absent; review dataset labels before running")


def run_baseline(dataset: PassageDataset, rag: PassageRetriever) -> dict:
    started = time.perf_counter()
    validate_labels(dataset, rag)
    ingestion_ms = (time.perf_counter() - started) * 1000
    rows = []
    for case in dataset.cases:
        rag.query_cache.clear()
        row = {
            **case.model_dump(), "first_relevant_rank": None,
            "hits": [], "error_type": None,
        }
        started = time.perf_counter()
        try:
            hits = rag.retrieve(case.query)
            row["hits"] = [
                {"rank": rank, "chunk_id": hit.chunk_id, "source_id": hit.source_id,
                 "section": hit.section, "url": hit.url, "score": hit.score,
                 "relevant": supports(case, hit), "text": hit.text}
                for rank, hit in enumerate(hits, 1)
            ]
            row["first_relevant_rank"] = next(
                (hit["rank"] for hit in row["hits"] if hit["relevant"]), None
            )
        except Exception as exc:
            row["error_type"] = type(exc).__name__
        row["elapsed_ms"] = (time.perf_counter() - started) * 1000
        rows.append(row)
    return {
        "report_schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "execution": "offline_lexical_retrieval_only",
        "dataset_version": dataset.version,
        "dataset_sha256": fingerprint(dataset.model_dump()),
        "corpus_sha256": fingerprint([
            {"id": chunk.chunk_id, "section": chunk.section, "text": chunk.text, "url": chunk.url}
            for chunk in rag._chunks
        ]),
        "retriever_sha256": fingerprint(Path(__file__).resolve().parents[1].joinpath(
            "app/services/rag_service.py").read_text(encoding="utf-8")),
        "settings": {"top_k": rag.top_k, "min_score": rag.min_score, "chunk_size_chars": rag.chunk_size},
        "chunk_count": len(rag._chunks), "ingestion_ms": ingestion_ms,
        "review": {"status": "pending", "dataset_role": "development_not_held_out"},
        "summary": summarize(rows),
        "by_category": {
            category: summarize([row for row in rows if row["category"] == category])
            for category in sorted({row["category"] for row in rows})
        },
        "results": rows,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Optional new JSON report; never overwritten")
    args = parser.parse_args(argv)
    try:
        if args.output is not None and args.output.exists():
            raise FileExistsError
        report = run_baseline(load_dataset(), build_retriever())
        if args.output is not None:
            save_report(report, args.output)
    except Exception as exc:
        print(f"Retrieval baseline failed ({type(exc).__name__}).")
        return 2
    print(json.dumps({"settings": report["settings"], "summary": report["summary"],
                      "by_category": report["by_category"]}, indent=2))
    for row in report["results"]:
        if row["category"] != "unsupported" and row["first_relevant_rank"] is None:
            print(f"MISS: {row['id']} — {row['query']}")
    # Baseline misses are observations, not a tuned quality gate.
    return 1 if report["summary"]["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())