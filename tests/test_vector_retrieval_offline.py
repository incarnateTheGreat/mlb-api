"""Vector retrieval runs offline: fake model, fake database, real corpus and lexical ranker."""

import sys
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import rag_service as rag_module
from app.services import vector_index as vector_module
from app.services.vector_index import VectorIndex, VectorIndexUnavailable, start_vector_index, vector_literal
from eval import retrieval_remote
from eval.retrieval import build_retriever, load_dataset

MODEL = "fake/model"


class FakeEmbedder:
    model_name = MODEL
    dimension = 3

    def __init__(self, *, wrong_shape=False):
        self.passage_calls: list[list[str]] = []
        self.wrong_shape = wrong_shape

    def embed_passages(self, texts):
        self.passage_calls.append(list(texts))
        return [[1.0, 0.0] if self.wrong_shape else [1.0, 0.0, 0.0] for _ in texts]

    def embed_query(self, text):
        return [0.0, 1.0, 0.0]


class FakeDatabase:
    """Records statements and answers the two reads by statement text."""

    def __init__(self, stored=(), nearest=()):
        self.stored = list(stored)
        self.nearest = list(nearest)
        self.calls: list[tuple[str, object]] = []

    def _conn(self):
        database = self

        class Conn:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def execute(self, statement, params=None):
                sql = " ".join(str(statement).split())
                database.calls.append((sql, params))
                if sql.startswith("SELECT chunk_id FROM rag_chunk_embeddings"):
                    return [(chunk_id,) for chunk_id in database.stored]
                if "ORDER BY e.embedding <=> query.v" in sql:
                    return database.nearest[: params["limit"]]
                return []

        return Conn()

    begin = connect = _conn

    def statements(self, prefix):
        return [params for sql, params in self.calls if sql.startswith(prefix)]


def _chunk(chunk_id, text="passage"):
    return SimpleNamespace(chunk_id=chunk_id, source_id=chunk_id.split(":")[0], text=text)


def _index(database, embedder=None, *, serving=True, factory=None):
    embedder = embedder or FakeEmbedder()
    return VectorIndex(factory or (lambda: embedder), database, model_name=MODEL, serving=serving)


# ---------------------------------------------------------------- index build

async def test_build_embeds_only_new_passages_and_removes_stale_ones():
    database = FakeDatabase(stored=["a:1", "gone:9"])
    embedder = FakeEmbedder()
    index = _index(database, embedder)

    await index.build([_chunk("a:1", "kept"), _chunk("b:2", "new text")])

    assert embedder.passage_calls == [["new text"]]  # Already-stored passages are not re-embedded.
    [insert] = database.statements("INSERT INTO rag_chunk_embeddings")
    assert [row["chunk_id"] for row in insert] == ["b:2"]
    assert insert[0]["embedding"] == "[1.0,0.0,0.0]" and insert[0]["model"] == MODEL
    [delete] = database.statements("DELETE FROM rag_chunk_embeddings")
    assert delete == {"model": MODEL, "keep": ["a:1", "b:2"]}
    assert database.calls[0][0] == "CREATE EXTENSION IF NOT EXISTS vector"
    assert index.status() | {"build_ms": None} == {
        "state": "ready", "serving": True, "model": MODEL, "dimensions": 3,
        "indexed_passages": 2, "embedded_on_build": 1, "build_ms": None, "error": None,
    }


async def test_unchanged_corpus_rebuild_embeds_nothing():
    database = FakeDatabase(stored=["a:1"])
    embedder = FakeEmbedder()
    await _index(database, embedder).build([_chunk("a:1")])
    assert embedder.passage_calls == [[]]
    assert database.statements("INSERT INTO rag_chunk_embeddings") == []


@pytest.mark.parametrize("failure", ["model_load", "wrong_shape"])
async def test_failed_build_reports_only_the_error_type_and_never_serves(failure):
    def broken_factory():
        raise OSError("secret-path /root/.cache and token")

    index = (_index(FakeDatabase(), factory=broken_factory) if failure == "model_load"
             else _index(FakeDatabase(), FakeEmbedder(wrong_shape=True)))

    await index.build([_chunk("a:1")])

    assert index.state == "failed" and not index.serving
    assert index.error == ("OSError" if failure == "model_load" else "ValueError")
    assert "secret" not in str(index.status())
    with pytest.raises(VectorIndexUnavailable):
        await index.search("anything", 3)


async def test_search_returns_similarity_pairs_in_database_order():
    database = FakeDatabase(stored=["a:1"], nearest=[("a:1", 0.91), ("b:2", 0.4)])
    index = _index(database)
    await index.build([_chunk("a:1"), _chunk("b:2")])

    assert await index.search("question", 1) == [("a:1", 0.91)]
    [params] = database.statements("WITH query AS")
    assert params == {"embedding": "[0.0,1.0,0.0]", "model": MODEL, "limit": 1}


def test_vector_literal_round_trips_floats_exactly():
    assert vector_literal([0.1, -2, 1e-07]) == "[0.1,-2.0,1e-07]"


def test_lexical_mode_never_builds_an_index_or_imports_the_model(monkeypatch):
    monkeypatch.setitem(sys.modules, "fastembed", None)  # Any import attempt would raise.
    rag = SimpleNamespace(vector_index=None)
    assert start_vector_index(SimpleNamespace(rag_retrieval_mode="lexical"), rag) is None
    assert rag.vector_index is None


# ---------------------------------------------------------------- RAG service

@pytest.fixture
def rag():
    retriever = build_retriever()
    retriever.ensure_ingested()
    return retriever


class StubIndex:
    def __init__(self, ranked, *, serving=True, ready=True, error=None):
        self.ranked, self.serving, self.ready, self.error = ranked, serving, ready, error
        self.queries: list[str] = []

    async def search(self, query, limit):
        self.queries.append(query)
        if self.error:
            raise self.error
        return self.ranked[:limit]

    def status(self):
        return {"state": "ready" if self.ready else "loading", "serving": self.serving}


def _ids(hits):
    return [hit.chunk_id for hit in hits]


async def test_search_without_an_index_is_exactly_lexical(rag):
    query = "What does OPS add together?"
    assert _ids(await rag.search(query)) == _ids(rag.retrieve(query))


async def test_hybrid_promotes_a_semantic_match_and_keeps_full_passages(rag):
    query = "OPS OBP SLG slugging"
    lexical = rag.retrieve(query, top_k=rag_module.CANDIDATE_DEPTH)
    assert len(lexical) >= 2
    # Semantic ranking only finds lexical #2; agreement lifts it over lexical #1.
    second = lexical[1].chunk_id
    rag.vector_index = StubIndex([(second, 0.9)])

    hits = await rag.search(query, top_k=3)

    assert _ids(hits)[0] == second
    assert hits[0].text and hits[0].url  # Joined back to the reviewed corpus passage.
    assert hits[0].score == pytest.approx(1 / 62 + 1 / 61)  # RRF, not a cosine.


async def test_hybrid_abstains_when_lexical_support_is_absent(rag):
    any_chunk = rag._chunks[0].chunk_id
    index = StubIndex([(any_chunk, 0.99)])
    rag.vector_index = index

    assert await rag.search("zzqx unanswerable gibberish") == []
    assert index.queries == []  # The model is not even consulted.


async def test_shadow_index_and_vector_errors_fall_back_to_lexical(rag):
    query = "How is FIP calculated?"
    expected = _ids(rag.retrieve(query))
    first = rag._chunks[0].chunk_id

    rag.vector_index = StubIndex([(first, 0.99)], serving=False)
    assert _ids(await rag.search(query)) == expected

    rag.vector_index = StubIndex([], error=TimeoutError())
    assert _ids(await rag.search(query)) == expected


async def test_unknown_vector_ids_are_ignored(rag):
    query = "What does OPS add together?"
    rag.vector_index = StubIndex([("deleted:passage", 0.99)])
    assert "deleted:passage" not in _ids(await rag.search(query))


async def test_compare_reports_none_until_the_index_is_ready(rag):
    rag.vector_index = StubIndex([], ready=False)
    rankings = await rag.compare("What is BABIP?")
    assert rankings["lexical"] and rankings["semantic"] is None and rankings["hybrid"] is None


async def test_every_hit_records_the_method_that_produced_it(rag):
    query = "OPS OBP SLG slugging"
    assert {hit.method for hit in await rag.search(query)} == {"lexical"}

    second = rag.retrieve(query, top_k=rag_module.CANDIDATE_DEPTH)[1].chunk_id
    rag.vector_index = StubIndex([(second, 0.9)])
    assert {hit.method for hit in await rag.search(query)} == {"hybrid"}
    rankings = await rag.compare(query)
    assert [hit.method for hit in rankings["semantic"]] == ["semantic"]
    assert {hit.method for hit in rankings["lexical"]} == {"lexical"}

    # A failed vector search falls back to lexical and must say so.
    rag.vector_index = StubIndex([], error=TimeoutError())
    assert {hit.method for hit in await rag.search(query)} == {"lexical"}


# ---------------------------------------------------------------- debug route

def _settings(**overrides):
    from app.config import get_settings
    return get_settings().model_copy(update=overrides)


@pytest.fixture
def debug_route(monkeypatch, rag):
    def use(**settings):
        monkeypatch.setattr("app.main.get_settings", lambda: _settings(**settings))
        monkeypatch.setattr("app.main.get_rag_service", lambda: rag)
        return TestClient(app)
    return use


def test_retrieval_debug_is_hidden_on_railway_unless_enabled(debug_route):
    client = debug_route(railway_environment="production", retrieval_debug_enabled=False)
    assert client.get("/health/retrieval").status_code == 404


def test_retrieval_debug_reports_rankings_per_method(debug_route, rag):
    first = rag.retrieve("What is BABIP?")[0].chunk_id
    rag.vector_index = StubIndex([(first, 0.7)])
    client = debug_route(railway_environment=None, rag_retrieval_mode="shadow")

    body = client.get("/health/retrieval", params={"q": "What is BABIP?"}).json()

    assert body["mode"] == "shadow" and body["corpus_passages"] == len(rag._chunks)
    assert body["rankings"]["semantic"][0] | {"text": None} == {
        "rank": 1, "chunk_id": first, "source_id": first.split(":")[0],
        "section": body["rankings"]["semantic"][0]["section"],
        "url": body["rankings"]["semantic"][0]["url"], "score": 0.7, "text": None,
    }
    assert body["rankings"]["hybrid"][0]["chunk_id"] == first


def test_retrieval_debug_comparison_failure_is_a_safe_503(debug_route, rag, monkeypatch):
    async def boom(query):
        raise RuntimeError("secret-dsn")
    monkeypatch.setattr(rag, "compare", boom)
    response = debug_route(railway_environment=None).get("/health/retrieval", params={"q": "OPS"})
    assert response.status_code == 503 and "secret" not in response.text


def test_retrieval_debug_without_index_reports_disabled(debug_route):
    body = debug_route(railway_environment=None).get("/health/retrieval").json()
    assert body["index"] == {"state": "disabled"} and "rankings" not in body


# ---------------------------------------------------------------- remote scorer

def test_remote_scorer_grades_each_method_with_the_offline_labels(rag):
    dataset = load_dataset()

    def fetch(query):
        lexical = [
            {"rank": rank, "chunk_id": hit.chunk_id, "source_id": hit.source_id, "section": hit.section,
             "url": hit.url, "score": hit.score, "text": hit.text}
            for rank, hit in enumerate(rag.retrieve(query), 1)
        ]
        return {"index": {"state": "ready"},
                "rankings": {"lexical": lexical, "semantic": lexical, "hybrid": None}}

    report = retrieval_remote.score(dataset, fetch)

    assert report["summary"]["semantic"]["hits"] == report["summary"]["lexical"]["hits"] > 0
    assert report["summary"]["hybrid"]["errors"] == len(dataset.cases)  # Index not serving hybrid.
    assert report["index"] == {"state": "ready"}
