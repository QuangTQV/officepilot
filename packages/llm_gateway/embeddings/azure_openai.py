from __future__ import annotations

import math
from typing import Any

import httpx

from packages.llm_gateway.types import AuthError, ProviderUnavailable, RateLimitError


class AzureOpenAIEmbeddingProvider:
    """Azure OpenAI embeddings through its OpenAI v1-compatible endpoint."""

    def __init__(
        self,
        *,
        endpoint: str,
        deployment: str,
        api_key: str,
        dimensions: int = 1536,
        batch_size: int = 64,
        timeout_s: int = 60,
    ) -> None:
        self.endpoint = endpoint.rstrip("/")
        self.model_id = deployment
        self.dim = dimensions
        self.api_key = api_key
        self.batch_size = batch_size
        self.timeout_s = timeout_s

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        vectors: list[list[float]] = []
        async with httpx.AsyncClient(timeout=self.timeout_s) as client:
            for start in range(0, len(texts), self.batch_size):
                vectors.extend(
                    await self._embed_batch(client, texts[start : start + self.batch_size])
                )
        return vectors

    async def _embed_batch(self, client: httpx.AsyncClient, texts: list[str]) -> list[list[float]]:
        try:
            response = await client.post(
                f"{self.endpoint}/openai/v1/embeddings",
                headers={"api-key": self.api_key},
                json={
                    "model": self.model_id,
                    "input": texts,
                    "dimensions": self.dim,
                    "encoding_format": "float",
                },
            )
        except httpx.HTTPError as exc:
            raise ProviderUnavailable("Azure OpenAI embeddings is unavailable") from exc
        if response.status_code == 401:
            raise AuthError("Azure OpenAI embeddings authentication failed")
        if response.status_code == 429:
            raise RateLimitError("Azure OpenAI embeddings rate limit reached")
        if response.is_error:
            raise ProviderUnavailable(
                f"Azure OpenAI embeddings returned HTTP {response.status_code}"
            )

        try:
            data: Any = response.json()["data"]
            ordered = sorted(data, key=lambda item: item["index"])
            if [item["index"] for item in ordered] != list(range(len(texts))):
                raise ValueError("Azure embeddings returned an incomplete batch")
            vectors = [item["embedding"] for item in ordered]
            if len(vectors) != len(texts):
                raise ValueError("Azure embeddings response count mismatch")
            for vector in vectors:
                if len(vector) != self.dim or not all(
                    isinstance(value, (int, float)) and math.isfinite(value) for value in vector
                ):
                    raise ValueError("Azure embeddings returned an invalid vector")
            return [[float(value) for value in vector] for vector in vectors]
        except (KeyError, TypeError, ValueError) as exc:
            raise ProviderUnavailable(
                "Azure OpenAI embeddings returned an invalid response"
            ) from exc
