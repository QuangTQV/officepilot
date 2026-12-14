import base64
from typing import Any
from urllib.parse import urlencode

import httpx

from packages.llm_gateway.types import (
    AuthError,
    Block,
    Capabilities,
    ChatRequest,
    ChatResponse,
    ContextTooLongError,
    HealthStatus,
    ProviderUnavailable,
    RateLimitError,
    Usage,
)


class OpenAICompatProvider:
    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str | None = None,
        context_tokens: int = 32768,
        api_key_header: str = "Authorization",
        api_key_prefix: str = "Bearer ",
        query_params: dict[str, str] | None = None,
        max_tokens_param: str = "max_tokens",
        temperature_param: str | None = "temperature",
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.context_tokens = context_tokens
        self.api_key_header = api_key_header
        self.api_key_prefix = api_key_prefix
        self.query_params = query_params or {}
        self.max_tokens_param = max_tokens_param
        self.temperature_param = temperature_param

    def _headers(self) -> dict[str, str]:
        if not self.api_key:
            return {}
        return {self.api_key_header: f"{self.api_key_prefix}{self.api_key}"}

    def _url(self, path: str) -> str:
        url = f"{self.base_url}/{path}"
        if self.query_params:
            url = f"{url}?{urlencode(self.query_params)}"
        return url

    def capabilities(self) -> Capabilities:
        return Capabilities(True, True, True, True, self.context_tokens)

    def _messages(self, req: ChatRequest) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for message in req.messages:
            text_parts: list[dict[str, Any]] = []
            tool_calls: list[dict[str, Any]] = []
            tool_results: list[dict[str, Any]] = []
            for block in message.content:
                if block.type == "text":
                    text_parts.append({"type": "text", "text": block.text or ""})
                elif block.type == "image" and block.data:
                    encoded = base64.b64encode(block.data).decode("ascii")
                    text_parts.append(
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/png;base64,{encoded}"},
                        }
                    )
                elif block.type == "tool_use":
                    tool_calls.append(
                        {
                            "id": block.tool_use_id or "",
                            "type": "function",
                            "function": {
                                "name": block.name,
                                "arguments": __import__("json").dumps(block.input or {}),
                            },
                        }
                    )
                elif block.type == "tool_result":
                    tool_results.append(
                        {
                            "role": "tool",
                            "tool_call_id": block.tool_use_id or "",
                            "content": block.text or "",
                        }
                    )
            if message.role == "system":
                result.append(
                    {"role": "system", "content": "\n".join(p["text"] for p in text_parts)}
                )
            elif tool_results:
                result.extend(tool_results)
            else:
                item: dict[str, Any] = {"role": message.role, "content": text_parts or ""}
                if tool_calls:
                    item["tool_calls"] = tool_calls
                result.append(item)
        return result

    def _payload(self, req: ChatRequest) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": self._messages(req),
        }
        if self.temperature_param:
            payload[self.temperature_param] = req.temperature
        payload[self.max_tokens_param] = req.max_tokens
        if req.tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": tool.description,
                        "parameters": tool.input_schema,
                    },
                }
                for tool in req.tools
            ]
        if req.response_schema:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "response", "schema": req.response_schema, "strict": True},
            }
        return payload

    async def chat(self, req: ChatRequest) -> ChatResponse:
        headers = self._headers()
        payload = self._payload(req)
        try:
            async with httpx.AsyncClient(timeout=req.timeout_s) as client:
                response = await client.post(
                    self._url("chat/completions"), headers=headers, json=payload
                )
        except httpx.HTTPError as exc:
            raise ProviderUnavailable("OpenAI-compatible provider is unavailable") from exc
        if response.status_code == 401:
            raise AuthError("LLM provider authentication failed")
        if response.status_code == 429:
            raise RateLimitError("LLM provider rate limit reached")
        if response.status_code in (400, 413) and "context" in response.text.lower():
            raise ContextTooLongError("LLM request exceeds context window")
        if response.is_error:
            raise ProviderUnavailable(f"LLM provider returned HTTP {response.status_code}")
        data = response.json()
        choice = data["choices"][0]
        message = choice["message"]
        blocks: list[Block] = []
        if message.get("content"):
            blocks.append(Block(type="text", text=message["content"]))
        for call in message.get("tool_calls", []):
            import json

            blocks.append(
                Block(
                    type="tool_use",
                    tool_use_id=call["id"],
                    name=call["function"]["name"],
                    input=json.loads(call["function"]["arguments"]),
                )
            )
        usage_data = data.get("usage", {})
        return ChatResponse(
            blocks,
            "tool_use" if message.get("tool_calls") else "end_turn",
            Usage(usage_data.get("prompt_tokens", 0), usage_data.get("completion_tokens", 0)),
            data.get("model", self.model),
        )

    async def health(self) -> HealthStatus:
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                response = await client.get(
                    self._url("models"),
                    headers=self._headers(),
                )
            return HealthStatus(response.is_success, f"HTTP {response.status_code}")
        except httpx.HTTPError:
            return HealthStatus(False, "provider unreachable")
