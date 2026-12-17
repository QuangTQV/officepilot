import base64
from typing import Any

import httpx

from packages.llm_gateway.types import (
    AuthError,
    Block,
    Capabilities,
    ChatRequest,
    ChatResponse,
    HealthStatus,
    ProviderUnavailable,
    RateLimitError,
    Usage,
    image_mime,
)


class AnthropicProvider:
    """Minimal Messages API adapter. Provider-specific wire format stays in this module."""

    def __init__(
        self, *, model: str, api_key: str, base_url: str = "https://api.anthropic.com"
    ) -> None:
        self.model, self.api_key, self.base_url = model, api_key, base_url.rstrip("/")

    def capabilities(self) -> Capabilities:
        return Capabilities(
            tool_calling=True, parallel_tools=True, vision=True, max_context_tokens=200000
        )

    async def chat(self, req: ChatRequest) -> ChatResponse:
        system = "\n".join(
            b.text or ""
            for m in req.messages
            if m.role == "system"
            for b in m.content
            if b.type == "text"
        )
        messages: list[dict[str, Any]] = []
        for msg in req.messages:
            if msg.role == "system":
                continue
            content: list[dict[str, Any]] = []
            for block in msg.content:
                if block.type == "text":
                    content.append({"type": "text", "text": block.text or ""})
                elif block.type == "image" and block.data:
                    content.append(
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": image_mime(block.data),
                                "data": base64.b64encode(block.data).decode(),
                            },
                        }
                    )
                elif block.type == "tool_use":
                    content.append(
                        {
                            "type": "tool_use",
                            "id": block.tool_use_id,
                            "name": block.name,
                            "input": block.input or {},
                        }
                    )
                elif block.type == "tool_result":
                    tool_result: dict[str, Any] = {
                        "type": "tool_result",
                        "tool_use_id": block.tool_use_id,
                        "content": block.text or "",
                    }
                    if block.is_error:
                        tool_result["is_error"] = True
                    content.append(tool_result)
            messages.append({"role": msg.role, "content": content})
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_tokens": req.max_tokens,
            "temperature": req.temperature,
        }
        if system:
            payload["system"] = system
        if req.tools:
            payload["tools"] = [
                {"name": t.name, "description": t.description, "input_schema": t.input_schema}
                for t in req.tools
            ]
        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        try:
            async with httpx.AsyncClient(timeout=req.timeout_s) as client:
                response = await client.post(
                    f"{self.base_url}/v1/messages", headers=headers, json=payload
                )
        except httpx.HTTPError as exc:
            raise ProviderUnavailable("Anthropic provider is unavailable") from exc
        if response.status_code == 401:
            raise AuthError("LLM provider authentication failed")
        if response.status_code == 429:
            raise RateLimitError("LLM provider rate limit reached")
        if response.is_error:
            raise ProviderUnavailable(f"LLM provider returned HTTP {response.status_code}")
        data = response.json()
        blocks = [
            Block(type="text", text=b["text"])
            if b["type"] == "text"
            else Block(type="tool_use", tool_use_id=b["id"], name=b["name"], input=b["input"])
            for b in data.get("content", [])
            if b["type"] in ("text", "tool_use")
        ]
        usage = data.get("usage", {})
        return ChatResponse(
            blocks,
            "tool_use" if data.get("stop_reason") == "tool_use" else "end_turn",
            Usage(usage.get("input_tokens", 0), usage.get("output_tokens", 0)),
            data.get("model", self.model),
        )

    async def health(self) -> HealthStatus:
        return HealthStatus(
            bool(self.api_key), "API key configured" if self.api_key else "API key missing"
        )
