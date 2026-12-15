from __future__ import annotations

import sys
from types import ModuleType

import pytest

from packages.llm_gateway.embeddings.local_sentence_transformers import (
    LocalSentenceTransformerEmbeddingProvider,
    _load_model,
)
from packages.llm_gateway.registry import LLMGateway
from packages.llm_gateway.types import ProviderUnavailable


class _Vectors:
    def tolist(self) -> list[list[float]]:
        return [[0.6, 0.8], [1.0, 0.0]]


class _FakeModel:
    def encode(self, texts: list[str], **kwargs: object) -> _Vectors:
        assert kwargs["normalize_embeddings"] is True
        assert kwargs["convert_to_numpy"] is True
        assert len(texts) == 2
        return _Vectors()


@pytest.mark.asyncio
async def test_local_embedding_provider_loads_lazily_and_returns_vectors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _load_model.cache_clear()
    calls: list[tuple[str, str | None]] = []

    class _SentenceTransformer:
        def __init__(self, model_name: str, *, device: str, cache_folder: str | None) -> None:
            calls.append((model_name, device))
            assert cache_folder is None

        def encode(self, texts: list[str], **kwargs: object) -> _Vectors:
            return _FakeModel().encode(texts, **kwargs)

    module = ModuleType("sentence_transformers")
    module.SentenceTransformer = _SentenceTransformer  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "sentence_transformers", module)
    provider = LocalSentenceTransformerEmbeddingProvider(
        model="test/model", dimensions=2, batch_size=2
    )

    vectors = await provider.embed(["xin chào", "nghỉ phép"])

    assert vectors == [[0.6, 0.8], [1.0, 0.0]]
    assert calls == [("test/model", "cpu")]
    _load_model.cache_clear()


@pytest.mark.asyncio
async def test_local_embedding_provider_rejects_wrong_dimensions() -> None:
    provider = LocalSentenceTransformerEmbeddingProvider(dimensions=3)
    with pytest.raises(ProviderUnavailable, match="invalid vectors"):
        provider._validate_batch(_Vectors(), 2)


def test_gateway_selects_local_embedding_without_azure_credentials(tmp_path) -> None:
    config = tmp_path / "llm.yaml"
    config.write_text(
        "profiles:\n  embedding:\n    provider: sentence_transformers\n"
        "    model: BAAI/bge-m3\n    dimensions: 1024\n"
        "    data_policy: local_only\n",
        encoding="utf-8",
    )
    gateway = LLMGateway(str(config))

    provider = gateway._embedding_provider(gateway._load()["embedding"])

    assert isinstance(provider, LocalSentenceTransformerEmbeddingProvider)
    assert provider.model_name == "BAAI/bge-m3"
    assert provider.dim == 1024
