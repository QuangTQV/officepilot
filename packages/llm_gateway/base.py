from typing import Protocol

from packages.llm_gateway.types import Capabilities, ChatRequest, ChatResponse, HealthStatus


class LLMProvider(Protocol):
    async def chat(self, req: ChatRequest) -> ChatResponse: ...
    async def health(self) -> HealthStatus: ...
    def capabilities(self) -> Capabilities: ...


class EmbeddingProvider(Protocol):
    model_id: str
    dim: int

    async def embed(self, texts: list[str]) -> list[list[float]]: ...
