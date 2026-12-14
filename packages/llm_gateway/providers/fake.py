from collections import deque

from packages.llm_gateway.types import (
    Block,
    Capabilities,
    ChatRequest,
    ChatResponse,
    HealthStatus,
)


class FakeProvider:
    """Deterministic provider for development and tests; never makes network calls."""

    def __init__(self, responses: list[ChatResponse] | None = None, model: str = "fake") -> None:
        self.responses = deque(responses or [])
        self.model = model
        self.requests: list[ChatRequest] = []

    async def chat(self, req: ChatRequest) -> ChatResponse:
        self.requests.append(req)
        if self.responses:
            return self.responses.popleft()
        return ChatResponse(
            [Block(type="text", text="LLM Gateway đang chạy ở chế độ giả lập.")],
            "end_turn",
            model=self.model,
        )

    async def health(self) -> HealthStatus:
        return HealthStatus(True, "fake provider")

    def capabilities(self) -> Capabilities:
        return Capabilities(tool_calling=True, parallel_tools=True, json_schema=True, vision=True)
