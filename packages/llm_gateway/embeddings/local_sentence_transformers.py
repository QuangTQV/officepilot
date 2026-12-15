from __future__ import annotations

import asyncio
import math
import threading
from functools import lru_cache
from typing import Any

from packages.llm_gateway.types import ProviderUnavailable

_MODEL_LOCK = threading.RLock()


@lru_cache(maxsize=2)
def _load_model(model_name: str, cache_folder: str | None) -> Any:
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError as exc:
        raise ProviderUnavailable(
            "Local embeddings require the optional 'local-embeddings' dependencies"
        ) from exc
    try:
        with _MODEL_LOCK:
            return SentenceTransformer(model_name, device="cpu", cache_folder=cache_folder)
    except Exception as exc:
        raise ProviderUnavailable("Local embedding model could not be loaded") from exc


class LocalSentenceTransformerEmbeddingProvider:
    """CPU-only local text embeddings through Sentence Transformers."""

    def __init__(
        self,
        *,
        model: str = "BAAI/bge-m3",
        dimensions: int = 1024,
        batch_size: int = 32,
        cache_folder: str | None = None,
    ) -> None:
        self.model_name = model
        self.dim = dimensions
        self.batch_size = batch_size
        self.cache_folder = cache_folder

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        return await asyncio.to_thread(self._embed_sync, texts)

    def _embed_sync(self, texts: list[str]) -> list[list[float]]:
        model = _load_model(self.model_name, self.cache_folder)
        vectors: list[list[float]] = []
        try:
            with _MODEL_LOCK:
                for start in range(0, len(texts), self.batch_size):
                    batch = texts[start : start + self.batch_size]
                    encoded = model.encode(
                        batch,
                        batch_size=self.batch_size,
                        normalize_embeddings=True,
                        convert_to_numpy=True,
                        show_progress_bar=False,
                    )
                    vectors.extend(self._validate_batch(encoded, len(batch)))
        except ProviderUnavailable:
            raise
        except Exception as exc:
            raise ProviderUnavailable("Local embedding inference failed") from exc
        return vectors

    def _validate_batch(self, encoded: Any, expected_count: int) -> list[list[float]]:
        try:
            vectors = encoded.tolist()
            if len(vectors) != expected_count:
                raise ValueError("embedding count mismatch")
            result: list[list[float]] = []
            for vector in vectors:
                if len(vector) != self.dim or not all(
                    isinstance(value, int | float) and math.isfinite(value) for value in vector
                ):
                    raise ValueError("invalid embedding vector")
                result.append([float(value) for value in vector])
            return result
        except (AttributeError, TypeError, ValueError) as exc:
            raise ProviderUnavailable("Local embedding model returned invalid vectors") from exc
