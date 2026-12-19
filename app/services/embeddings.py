"""Local text embeddings for vector retrieval.

fastembed runs an ONNX export of the model on CPU inside this process: no embedding
API, no per-call cost. The package import and the model download (~67 MB on first
use) happen only when vector retrieval is enabled, never in lexical mode.
"""

from typing import Protocol


class Embedder(Protocol):
    model_name: str
    dimension: int

    def embed_passages(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class FastEmbedEmbedder:
    """Blocking model load and inference; callers run these in a worker thread."""

    def __init__(self, model_name: str, cache_dir: str | None = None) -> None:
        from fastembed import TextEmbedding

        self.model_name = model_name
        self.dimension = TextEmbedding.get_embedding_size(model_name)
        self._model = TextEmbedding(model_name=model_name, cache_dir=cache_dir)

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        return [vector.tolist() for vector in self._model.passage_embed(texts)]

    def embed_query(self, text: str) -> list[float]:
        return next(iter(self._model.query_embed(text))).tolist()
