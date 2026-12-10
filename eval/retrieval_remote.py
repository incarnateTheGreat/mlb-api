"""Score a deployment's lexical, semantic and hybrid rankings on the passage dataset.

The embedding model runs on the server; this client only calls
GET /health/retrieval?q=... (shadow or hybrid mode, debug route enabled).
Grading reuses the offline baseline's labels and metrics unchanged.
"""

import argparse
import json
import ssl
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import truststore

from eval.retrieval import DATASET_PATH, PassageDataset, load_dataset, summarize, supports
from eval.retrieval_compare import rank_changes

METHODS = ("lexical", "semantic", "hybrid")


def score(dataset: PassageDataset, fetch) -> dict:
    """`fetch(query)` returns the /health/retrieval body for one question."""
    results: dict[str, list[dict]] = {method: [] for method in METHODS}
    index_status = None
    for case in dataset.cases:
        body, error = None, None
        try:
            body = fetch(case.query)
        except Exception as exc:
            error = type(exc).__name__
        if body is not None and index_status is None:
            index_status = body.get("index")
        for method in METHODS:
            ranking = (body or {}).get("rankings", {}).get(method)
            row = {**case.model_dump(), "first_relevant_rank": None, "hits": [],
                   "error_type": error or (None if ranking is not None else "IndexNotReady")}
            for hit in ranking or []:
                relevant = supports(case, SimpleNamespace(**hit))
                row["hits"].append({"rank": hit["rank"], "section": hit["section"], "relevant": relevant})
                if relevant and row["first_relevant_rank"] is None:
                    row["first_relevant_rank"] = hit["rank"]
            results[method].append(row)
    return {
        "dataset_version": dataset.version,
        "review": {"status": "pending", "dataset_role": "development_not_held_out"},
        "index": index_status,
        "summary": {method: summarize(rows) for method, rows in results.items()},
        "changes_vs_lexical": {
            method: rank_changes({"results": results["lexical"]}, {"results": results[method]})
            for method in ("semantic", "hybrid")
        },
        "results": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True, help="e.g. https://web-production-5d4f51.up.railway.app")
    parser.add_argument("--dataset", type=Path, default=DATASET_PATH)
    args = parser.parse_args(argv)

    dataset = load_dataset(args.dataset)
    verify = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    with httpx.Client(base_url=args.base_url.rstrip("/"), verify=verify, timeout=30) as client:
        def fetch(query: str) -> dict:
            response = client.get("/health/retrieval", params={"q": query})
            response.raise_for_status()
            return response.json()

        report = score(dataset, fetch)

    print(json.dumps({"index": report["index"], "summary": report["summary"],
                      "changes_vs_lexical": report["changes_vs_lexical"]}, indent=2))
    errors = sum(report["summary"][method]["errors"] for method in METHODS)
    if errors:
        print(f"{errors} rows had errors (index not ready, debug route disabled, or network).",
              file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
