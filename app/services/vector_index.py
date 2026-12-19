"""
pgvector storage and exact cosine search for corpus passages.

Only vectors and ids live in the database; passage text stays in the reviewed
corpus files and is joined back by chunk id. A chunk id embeds a hash of its
text, so an edited passage gets a new id: sync embeds new ids and deletes ids
that left the corpus, per model. Search is exact (no ANN index) because the
corpus is ~50 passages.

The index builds in the background at startup. Until it is ready, or if it
fails, retrieval stays lexical; nothing here can take the copilot down.
"""

import asyncio
import logging
import time
from typing import Callable, Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.services.embeddings import Embedder

logger = logging.getLogger(__name__)

IndexState = Literal["loading", "ready", "failed"]

SCHEMA = (
    "CREATE EXTENSION IF NOT EXISTS vector",
    """
    CREATE TABLE IF NOT EXISTS rag_chunk_embeddings (
        model TEXT NOT NULL,
        chunk_id TEXT NOT NULL,
        source_id TEXT NOT NULL,
        dimensions INTEGER NOT NULL,
        embedding vector NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY (model, chunk_id)
    )
    """,
)

# Vectors cross the driver as text and are cast in SQL, so no driver codec is needed.
_SELECT_IDS = text("SELECT chunk_id FROM rag_chunk_embeddings WHERE model = :model")
_INSERT = text("""
    INSERT INTO rag_chunk_embeddings (model, chunk_id, source_id, dimensions, embedding)
    VALUES (:model, :chunk_id, :source_id, :dimensions, CAST(CAST(:embedding AS TEXT) AS vector))
    ON CONFLICT (model, chunk_id) DO NOTHING
""")
_DELETE_STALE = text("""
    DELETE FROM rag_chunk_embeddings
    WHERE model = :model AND NOT (chunk_id = ANY(CAST(:keep AS TEXT[])))
""")
_NEAREST = text("""
    WITH query AS (SELECT CAST(CAST(:embedding AS TEXT) AS vector) AS v)
    SELECT e.chunk_id, 1 - (e.embedding <=> query.v) AS similarity
    FROM rag_chunk_embeddings e, query
    WHERE e.model = :model
    ORDER BY e.embedding <=> query.v, e.chunk_id
    LIMIT :limit
""")


class VectorIndexUnavailable(Exception):
    """The index is not ready; callers fall back to lexical retrieval."""


def vector_literal(vector: list[float]) -> str:
    return "[" + ",".join(repr(float(value)) for value in vector) + "]"


class VectorIndex:
    def __init__(
        self,
        embedder_factory: Callable[[], Embedder],
        engine: AsyncEngine,
        *,
        model_name: str,
        serving: bool,
    ) -> None:
        self._embedder_factory = embedder_factory
        self._engine = engine
        self._embedder: Embedder | None = None
        self.model_name = model_name
        # Shadow mode builds and answers comparisons but never serves the copilot.
        self.serving_enabled = serving
        self.state: IndexState = "loading"
        self.error: str | None = None
        self.indexed = 0
        self.embedded_on_build = 0
        self.build_ms: int | None = None

    @property
    def ready(self) -> bool:
        return self.state == "ready"

    @property
    def serving(self) -> bool:
        return self.serving_enabled and self.ready

    async def build(self, chunks) -> None:
        """Load the model, then embed only passages missing for this model."""
        started = time.monotonic()
        try:
            embedder = await asyncio.to_thread(self._embedder_factory)
            async with self._engine.begin() as conn:
                for statement in SCHEMA:
                    await conn.execute(text(statement))
                stored = {row[0] for row in await conn.execute(_SELECT_IDS, {"model": self.model_name})}

            missing = [chunk for chunk in chunks if chunk.chunk_id not in stored]
            vectors = await asyncio.to_thread(embedder.embed_passages, [c.text for c in missing])
            if len(vectors) != len(missing) or any(len(v) != embedder.dimension for v in vectors):
                raise ValueError("Embedding shape mismatch")

            async with self._engine.begin() as conn:
                if missing:
                    await conn.execute(_INSERT, [
                        {"model": self.model_name, "chunk_id": chunk.chunk_id,
                         "source_id": chunk.source_id, "dimensions": embedder.dimension,
                         "embedding": vector_literal(vector)}
                        for chunk, vector in zip(missing, vectors)
                    ])
                await conn.execute(_DELETE_STALE, {
                    "model": self.model_name, "keep": [chunk.chunk_id for chunk in chunks],
                })

            self._embedder = embedder
            self.indexed = len(chunks)
            self.embedded_on_build = len(missing)
            self.state = "ready"
            logger.info("Vector index ready model=%s passages=%d embedded=%d",
                        self.model_name, self.indexed, self.embedded_on_build)
        except Exception as exc:
            self.state = "failed"
            self.error = type(exc).__name__
            logger.warning("Vector index build failed (%s); retrieval stays lexical", self.error)
        finally:
            self.build_ms = int((time.monotonic() - started) * 1000)

    async def search(self, query: str, limit: int) -> list[tuple[str, float]]:
        """(chunk_id, cosine similarity) pairs, most similar first."""
        if self._embedder is None or not self.ready:
            raise VectorIndexUnavailable(self.state)
        vector = await asyncio.to_thread(self._embedder.embed_query, query)
        async with self._engine.connect() as conn:
            rows = await conn.execute(_NEAREST, {
                "embedding": vector_literal(vector), "model": self.model_name, "limit": limit,
            })
            return [(row[0], float(row[1])) for row in rows]

    def status(self) -> dict:
        return {
            "state": self.state,
            "serving": self.serving,
            "model": self.model_name,
            "dimensions": self._embedder.dimension if self._embedder else None,
            "indexed_passages": self.indexed,
            "embedded_on_build": self.embedded_on_build,
            "build_ms": self.build_ms,
            "error": self.error,
        }


def start_vector_index(settings, rag) -> asyncio.Task | None:
    """Attach an index to the RAG service and build it in the background."""
    if settings.rag_retrieval_mode == "lexical":
        return None
    from app.database import get_engine
    from app.services.embeddings import FastEmbedEmbedder

    rag.ensure_ingested()
    index = VectorIndex(
        lambda: FastEmbedEmbedder(settings.rag_embedding_model, settings.rag_embedding_cache_dir),
        get_engine(),
        model_name=settings.rag_embedding_model,
        serving=settings.rag_retrieval_mode == "hybrid",
    )
    rag.vector_index = index
    return asyncio.create_task(index.build(list(rag._chunks)))
