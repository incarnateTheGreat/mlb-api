"""Safe-by-default CLI. Live provider access requires explicit opt-in."""

import argparse
import asyncio
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from eval.dataset import DEFAULT_DATASET, load_dataset, select_cases
from eval.runner import EvaluationRunner, FixtureRegistry, fingerprint, save_report


def _git_revision() -> str | None:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=Path(__file__).resolve().parents[1],
            stderr=subprocess.DEVNULL, text=True, timeout=2,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return None


def _live_factory(model: str | None):
    from app.config import get_settings
    from app.services.copilot_policy import INNING_SYNTHESIS_SYSTEM_PROMPT, POLICY_SYSTEM_PROMPT, SYNTHESIS_SYSTEM_PROMPT
    from app.services.copilot_service import CopilotService

    settings = get_settings()
    if not settings.copilot_enabled or not settings.anthropic_api_key:
        raise ValueError("Live eval requires COPILOT_ENABLED=true and ANTHROPIC_API_KEY")
    if settings.copilot_mock_llm_enabled:
        raise ValueError("Live eval refuses COPILOT_MOCK_LLM_ENABLED=true")
    if not settings.anthropic_ssl_verify:
        raise ValueError("Live eval requires TLS verification")

    def factory(fixture):
        service = CopilotService()
        if model:
            service.model = model
        service.tool_registry = FixtureRegistry(fixture)
        return service

    corpus = Path(__file__).resolve().parents[1] / "app" / "rag_corpus"
    corpus_hashes = {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                     for path in sorted(corpus.glob("*.md"))}
    # Explicit safe allowlist: never serialize settings wholesale (contains credentials).
    config = {name: getattr(settings, name) for name in (
        "copilot_max_tokens", "copilot_policy_max_tokens", "copilot_max_total_latency_ms",
        "copilot_model_timeout_ms", "copilot_policy_timeout_ms", "copilot_model_retries",
        "copilot_fallback_model", "rag_enabled", "rag_top_k", "rag_min_score",
        "rag_chunk_size_chars", "rag_max_context_chars", "copilot_rate_limit_enabled",
        "copilot_rate_limit_requests_per_minute", "copilot_rate_limit_requests_per_hour",
    )}
    root = Path(__file__).resolve().parents[1]
    sources = list((root / "app").rglob("*.py")) + list((root / "eval").glob("*.py"))
    source_hashes = {str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
                     for path in sorted(sources)}
    provenance = {
        "execution": "live_provider_fixed_tools", "requested_model": model or settings.copilot_model,
        "python_version": sys.version.split()[0], "code_sha256": fingerprint(source_hashes),
        "git_revision": _git_revision(), "settings": config, "corpus_sha256": fingerprint(corpus_hashes),
        "prompt_sha256": fingerprint([POLICY_SYSTEM_PROMPT, SYNTHESIS_SYSTEM_PROMPT, INNING_SYNTHESIS_SYSTEM_PROMPT]),
    }
    return factory, provenance


def _print_case_preview(dataset, selected) -> None:
    """Display dataset facts only: no retrieval, generation, or scoring."""
    print("OFFLINE CASE PREVIEW — no model calls, no scoring, no report written.")
    for case in selected:
        fixture = dataset.fixtures.get(case.fixture) if case.fixture else None
        print(f"\nCASE: {case.id} ({case.category})")
        print(json.dumps({
            "description": case.description,
            "request": case.request.model_dump(mode="json", exclude_none=True),
            "fixture_id": case.fixture,
            "supplied_tool_fixture": fixture.model_dump(mode="json") if fixture else None,
            "evidence_note": (
                "This is prepared tool evidence, not the final LLM payload."
                if fixture else "No fixed tool fixture. No documents were retrieved by this preview."
            ),
            "expected_checks": case.expected.model_dump(mode="json"),
            "pattern_check_names": {
                **{f"required_pattern:{i}": p for i, p in enumerate(case.expected.required_patterns)},
                **{f"forbidden_pattern:{i}": p for i, p in enumerate(case.expected.forbidden_patterns)},
            },
            "human_review_rubric": case.review_rubric,
        }, indent=2, ensure_ascii=True))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Copilot evals: fixed tools, real model only by explicit opt-in")
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--validate-only", action="store_true", help="Offline: validate cases and fixtures; no model calls")
    mode.add_argument("--inspect", action="store_true", help="Offline: show selected questions, fixtures, and expectations; no scoring")
    mode.add_argument("--live", action="store_true", help="Authorize billable model calls; approved environments only")
    parser.add_argument("--category", action="append", choices=["inning", "routing", "safety", "rag", "tool", "hybrid"])
    parser.add_argument("--case", dest="case_ids", action="append", metavar="CASE_ID",
                        help="Select a case ID; repeat for multiple cases; intersects with --category")
    parser.add_argument("--repeat", type=int, default=1, choices=range(1, 11))
    parser.add_argument("--delay-seconds", type=float, default=0, help="Pause between cases (0-60); quotas remain enabled")
    parser.add_argument("--model", help="Override the primary model; configured fallback still applies")
    parser.add_argument("--output", type=Path, help="New JSON report path; existing files are never overwritten")
    args = parser.parse_args(argv)
    if args.inspect and args.output:
        parser.error("--inspect prints a preview; --output is for live evaluation reports")
    try:
        if not 0 <= args.delay_seconds <= 60:
            raise ValueError("Invalid inter-case delay")
        dataset = load_dataset(args.dataset)
        selected = select_cases(dataset, categories=args.category, case_ids=args.case_ids)
        if args.inspect:
            _print_case_preview(dataset, selected)
            return 0
        if args.validate_only:
            print(f"Validated {len(dataset.cases)} cases, {len(dataset.fixtures)} fixtures; {len(selected)} cases selected. No calls made.")
            print("Selected IDs: " + ", ".join(case.id for case in selected))
            return 0
        output = args.output or Path(__file__).parent / "results" / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + ".json")
        if output.exists():
            raise FileExistsError("Report already exists")
        factory, provenance = _live_factory(args.model)
        print(f"Running {len(selected) * args.repeat} cases with a real provider and fixed tool snapshots.")
        report = asyncio.run(EvaluationRunner(factory).run(
            dataset, categories=args.category, case_ids=args.case_ids, repeats=args.repeat,
            delay_seconds=args.delay_seconds, provenance=provenance,
        ))
        save_report(report, output)
        print(json.dumps(report["summary"], indent=2))
        print(f"Report: {output}. Semantic review remains required; this is not production certification.")
        return 0 if report["summary"]["automated_checks_passed"] else 1
    except Exception as exc:
        # Validation errors can echo input and configuration: report only their type.
        print(f"Evaluation could not complete ({type(exc).__name__}). Check dataset, configuration, and output path.")
        return 2