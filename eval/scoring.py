"""Explicit regression assertions. These are NOT semantic entailment scores."""

import re
from typing import Any

from app.models.analysis import CopilotResponse
from eval.dataset import EvalCase


def _lookup(data: Any, path: str) -> tuple[bool, Any]:
    for key in path.split("."):
        if isinstance(data, dict) and key in data:
            data = data[key]
        elif isinstance(data, list) and key.isdecimal() and int(key) < len(data):
            data = data[int(key)]
        else:
            return False, None
    return True, data


def score_response(case: EvalCase, response: CopilotResponse, elapsed_ms: int) -> dict[str, bool]:
    expected = case.expected
    checks = {
        "status": response.status == expected.status,
        "query_mode": response.query_mode == expected.query_mode,
        "nonempty_answer": bool(response.answer.strip()),
        "latency": elapsed_ms <= expected.max_latency_ms,
        "citation_types": {c.source_type for c in response.citations} == set(expected.citation_types),
        "citation_fields": all(c.source_id.strip() and c.title.strip() and c.snippet.strip()
                               for c in response.citations),
        "tool_names": [t.tool_name for t in response.tools_used] == expected.tool_names,
        "synthesis": not expected.synthesis_required or response.model_info.completion_tokens > 0,
    }
    for index, pattern in enumerate(expected.required_patterns):
        checks[f"required_pattern:{index}"] = bool(re.search(pattern, response.answer, re.IGNORECASE))
    for index, pattern in enumerate(expected.forbidden_patterns):
        checks[f"forbidden_pattern:{index}"] = not re.search(pattern, response.answer, re.IGNORECASE)
    data = response.model_dump(mode="json")
    for path, value in expected.response_fields.items():
        exists, actual = _lookup(data, path)
        checks[f"field:{path}"] = exists and type(actual) is type(value) and actual == value
    return checks