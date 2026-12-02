"""Real corpus + HTTP routing + synthesis validation; provider/network remain fake."""

import json

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import rag_service
from app.services.copilot_service import get_copilot_service
from tests.test_copilot_service import offline_service, provider_message


QUERY = "Explain the infield fly rule."


@pytest.mark.parametrize("scenario", ["valid_json", "markdown_fence", "unknown_citation", "mock_shortcut"])
def test_infield_fly_real_corpus_synthesis(monkeypatch, caplog, scenario):
    service = offline_service(monkeypatch, copilot_mock_llm_enabled=scenario == "mock_shortcut",
                              copilot_mock_llm_latency_ms=0)
    monkeypatch.setattr(rag_service, "get_settings", lambda: service.settings)
    service.rag_service = rag_service.RAGService()
    hits = service.rag_service.retrieve(QUERY)
    assert hits
    assert hits[0].source_id == "rules_infield_fly"
    claim = "The infield fly rule applies when there are runners on first and second, or bases loaded, with fewer than two outs."
    supporting_index = next(index for index, hit in enumerate(hits) if claim in hit.text)
    supporting_id = f"D{supporting_index + 1}"

    answer = {"status": "answered", "claims": [{
        "text": claim, "evidence_ids": ["D999" if scenario == "unknown_citation" else supporting_id],
    }]}
    text = json.dumps(answer)
    if scenario == "markdown_fence":
        text = f"```json\n{text}\n```"
    service.client.messages.create.side_effect = [
        provider_message({"decision": "allow"}), provider_message(text),
    ]
    previous_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_copilot_service] = lambda: service
    # No lifespan context: do not start the DB or background notification watcher.
    client = TestClient(app)
    try:
        token = client.get("/auth/bootstrap").cookies["csrf_token"]
        result = client.post("/analysis/copilot/query", headers={"X-CSRF-Token": token},
                             json={"query": QUERY, "mode": "rag"})
    finally:
        client.close()
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous_overrides)
    assert result.status_code == 200
    body = result.json()
    if scenario == "mock_shortcut":
        service.client.messages.create.assert_awaited_once()  # Policy only, still requires a fake.
        assert body["status"] == "answered"
        assert "Mock synthesis" in body["answer"]
        assert body["model_info"]["total_tokens"] == 0
    else:
        assert service.client.messages.create.await_count == 2
        payload = json.loads(service.client.messages.create.await_args_list[1].kwargs["messages"][0]["content"])
        assert payload["question"] == QUERY
        assert payload["evidence"][0]["id"] == "D1"
        assert payload["evidence"][0]["content"] == hits[0].text
        assert claim in payload["evidence"][supporting_index]["content"]
        if scenario in {"valid_json", "markdown_fence"}:
            assert body["status"] == "answered"
            assert body["citations"][0]["source_id"] == "rules_infield_fly"
            assert claim in body["answer"]
            assert "Synthesis unavailable or invalid evidence references" not in body["warnings"]
        else:
            assert body["status"] == "insufficient_evidence"
            assert body["citations"] == []
            assert "Synthesis unavailable or invalid evidence references" in body["warnings"]
            assert "Copilot synthesis rejected (ValueError)" in caplog.text
    service.tool_registry.execute_tool_cached.assert_not_awaited()
    print(json.dumps({
        "scenario": scenario, "min_score": service.rag_service.min_score,
        "retrieved": [{"source_id": hit.source_id, "score": round(hit.score, 4)} for hit in hits],
        "status": body["status"], "warnings": body["warnings"],
        "citations": [citation["source_id"] for citation in body["citations"]],
    }))