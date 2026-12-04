"""One evaluation engine with failure-inclusive reporting and fixed tool replay."""

import asyncio
import hashlib
import json
import math
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Protocol

from app.models.analysis import CopilotRequest, CopilotResponse
from eval.dataset import Dataset, EvalCase, ToolFixture, select_cases
from eval.scoring import score_response


class QueryService(Protocol):
    async def query(self, request: CopilotRequest) -> CopilotResponse: ...


class FixtureRegistry:
    """No live fallback, including for unexpected classifier/tool selections."""

    def __init__(self, fixture: ToolFixture | None):
        self.fixture = fixture.model_copy(deep=True) if fixture else None
        self.misses = 0

    async def execute_tool_cached(self, tool_name: str, **kwargs) -> dict:
        # Preserve the asynchronous registry interface and yield to cancellation.
        await asyncio.sleep(0)
        fixture = self.fixture
        if fixture is None or tool_name != fixture.tool_name or kwargs != fixture.arguments:
            self.misses += 1
            return {"success": False, "error": "No matching evaluation fixture", "cached": False}
        return {"success": True, "data": fixture.model_copy(deep=True).data, "cached": False}


def fingerprint(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True).encode()).hexdigest()


def percentile95(values: list[int]) -> int:
    return sorted(values)[math.ceil(len(values) * 0.95) - 1] if values else 0


class EvaluationRunner:
    def __init__(self, service_factory: Callable[[ToolFixture | None], QueryService]):
        self.service_factory = service_factory

    async def _run_case(self, case: EvalCase, fixture: ToolFixture | None, repeat: int) -> dict:
        started = time.monotonic()
        result = {
            "case_id": case.id, "category": case.category, "repeat": repeat,
            "request": case.request.model_dump(mode="json"), "fixture": case.fixture,
            "expectations": case.expected.model_dump(mode="json"),
            "passed": False, "checks": {}, "error_type": None, "response": None,
            "review": {"status": "pending", "rubric": case.review_rubric, "notes": ""},
        }
        try:
            service = self.service_factory(fixture)
            response = await service.query(case.request.model_copy(deep=True))
            elapsed = int((time.monotonic() - started) * 1000)
            checks = score_response(case, response, elapsed)
            registry = getattr(service, "tool_registry", None)
            if isinstance(registry, FixtureRegistry):
                checks["fixture_calls_matched"] = registry.misses == 0
            result.update(checks=checks, passed=all(checks.values()), response=response.model_dump(mode="json"))
        except Exception as exc:
            # Never include exception messages, tracebacks, or provider response bodies.
            result["error_type"] = type(exc).__name__
        result["elapsed_ms"] = int((time.monotonic() - started) * 1000)
        return result

    async def run(self, dataset: Dataset, *, categories: list[str] | None = None,
                  case_ids: list[str] | None = None, repeats: int = 1,
                  delay_seconds: float = 0, provenance: dict | None = None) -> dict:
        if not 1 <= repeats <= 10:
            raise ValueError("Repeats must be between 1 and 10")
        if not 0 <= delay_seconds <= 60:
            raise ValueError("Delay must be between 0 and 60 seconds")
        cases = select_cases(dataset, categories=categories, case_ids=case_ids)
        results = []
        for repeat in range(1, repeats + 1):
            for case in cases:
                if results and delay_seconds:
                    await asyncio.sleep(delay_seconds)
                fixture = dataset.fixtures.get(case.fixture) if case.fixture else None
                results.append(await self._run_case(case, fixture, repeat))
        return self._report(dataset, cases, results, repeats, delay_seconds, provenance)

    @staticmethod
    def _report(dataset, cases, results, repeats, delay_seconds, provenance):
        passed = sum(result["passed"] for result in results)
        errors = sum(result["error_type"] is not None for result in results)
        p95 = percentile95([result["elapsed_ms"] for result in results])
        pass_rate = passed / len(results)
        gates_passed = (errors == 0 and pass_rate >= dataset.gates.min_pass_rate
                        and p95 <= dataset.gates.max_p95_latency_ms)
        responses = [result["response"] for result in results if result["response"] is not None]
        by_category = {}
        for category in sorted({case.category for case in cases}):
            rows = [row for row in results if row["category"] == category]
            by_category[category] = {"total": len(rows), "passed": sum(row["passed"] for row in rows)}
        return {
            "report_schema_version": 2,
            "run_id": str(uuid.uuid4()), "generated_at": datetime.now(timezone.utc).isoformat(),
            "dataset": {"name": dataset.name, "version": dataset.version,
                        "sha256": fingerprint(dataset.model_dump(mode="json")),
                        "selected_ids": [case.id for case in cases], "repeats": repeats,
                        "delay_seconds": delay_seconds},
            "provenance": provenance or {"execution": "injected_service"},
            "gates": dataset.gates.model_dump(),
            "summary": {
                "total_cases": len(results), "passed": passed, "failed": len(results) - passed,
                "errors": errors, "pass_rate": pass_rate, "p95_latency_ms": p95,
                "automated_checks_passed": gates_passed, "semantic_review": "pending",
                "reported_policy_tokens": sum(r["policy_tokens"] for r in responses),
                "reported_generation_tokens": sum(r["model_info"]["total_tokens"] for r in responses),
            },
            "by_category": by_category, "cases": results,
        }


def save_report(report: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Refuse to silently overwrite a previous experiment or input dataset.
    with path.open("x", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, ensure_ascii=True)
        handle.write("\n")