import base64
import json
import socket
from collections.abc import AsyncIterator, Awaitable, Callable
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
    image_mime,
)


def _parse_tool_call_block(tool_call_id: str, name: str, raw_arguments: str) -> Block:
    try:
        loaded = json.loads(raw_arguments) if raw_arguments else {}
    except json.JSONDecodeError:
        loaded = {}
    parsed: dict[str, Any] = loaded if isinstance(loaded, dict) else {}
    return Block(
        type="tool_use",
        tool_use_id=tool_call_id,
        name=name,
        input=parsed,
        raw_arguments=raw_arguments,
    )


def _raise_for_error_status(status_code: int, body_text: str) -> None:
    if status_code == 401:
        raise AuthError("LLM provider authentication failed")
    if status_code == 429:
        raise RateLimitError("LLM provider rate limit reached")
    if status_code in (400, 413) and "context" in body_text.lower():
        raise ContextTooLongError("LLM request exceeds context window")
    if status_code >= 400:
        raise ProviderUnavailable(f"LLM provider returned HTTP {status_code}")


def _connection_error(exc: httpx.HTTPError) -> ProviderUnavailable:
    current: BaseException | None = exc
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, socket.gaierror):
            return ProviderUnavailable(
                "OpenAI-compatible provider hostname could not be resolved; "
                "check the endpoint setting and DNS."
            )
        current = current.__cause__ or current.__context__
    return ProviderUnavailable("OpenAI-compatible provider is unavailable")


async def _iter_sse_events(response: httpx.Response) -> AsyncIterator[dict[str, Any]]:
    async for line in response.aiter_lines():
        if not line or line.startswith(":") or not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if not payload:
            continue
        if payload == "[DONE]":
            break
        try:
            chunk = json.loads(payload)
        except json.JSONDecodeError:
            continue
        if isinstance(chunk, dict):
            yield chunk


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
            parts: list[dict[str, Any]] = []
            text_chunks: list[str] = []
            has_image = False
            tool_calls: list[dict[str, Any]] = []
            tool_results: list[dict[str, Any]] = []
            for block in message.content:
                if block.type == "text":
                    text = block.text or ""
                    text_chunks.append(text)
                    parts.append({"type": "text", "text": text})
                elif block.type == "image" and block.data:
                    has_image = True
                    encoded = base64.b64encode(block.data).decode("ascii")
                    parts.append(
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:{image_mime(block.data)};base64,{encoded}"},
                        }
                    )
                elif block.type == "tool_use":
                    raw_args = (
                        block.raw_arguments
                        if block.raw_arguments is not None
                        else json.dumps(block.input or {}, ensure_ascii=False)
                    )
                    tool_calls.append(
                        {
                            "id": block.tool_use_id or "",
                            "type": "function",
                            "function": {
                                "name": block.name,
                                "arguments": raw_args,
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
                result.append({"role": "system", "content": "\n".join(text_chunks)})
            elif tool_results:
                result.extend(tool_results)
                if has_image:
                    result.append({"role": "user", "content": parts})
            else:
                item: dict[str, Any] = {"role": message.role}
                joined_text = "\n".join(text_chunks)
                if has_image:
                    item["content"] = parts
                elif joined_text or not tool_calls:
                    item["content"] = joined_text
                if tool_calls:
                    item["tool_calls"] = tool_calls
                result.append(item)
        return result

    def _payload(self, req: ChatRequest, *, stream: bool = False) -> dict[str, Any]:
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
        if stream:
            payload["stream"] = True
            payload["stream_options"] = {"include_usage": True}
        return payload

    async def chat(self, req: ChatRequest) -> ChatResponse:
        headers = self._headers()
        payload = self._payload(req, stream=False)
        try:
            async with httpx.AsyncClient(timeout=req.timeout_s) as client:
                response = await client.post(
                    self._url("chat/completions"), headers=headers, json=payload
                )
        except httpx.HTTPError as exc:
            raise _connection_error(exc) from exc
        if response.is_error:
            _raise_for_error_status(response.status_code, response.text)
        data = response.json()
        choice = data["choices"][0]
        message = choice["message"]
        blocks: list[Block] = []
        if message.get("content"):
            blocks.append(Block(type="text", text=message["content"]))
        raw_calls = message.get("tool_calls") or []
        for call in raw_calls:
            fn = call["function"]
            raw_args = fn.get("arguments")
            if not isinstance(raw_args, str):
                raw_args = json.dumps(raw_args or {}, ensure_ascii=False)
            blocks.append(_parse_tool_call_block(call["id"], fn["name"], raw_args))
        usage_data = data.get("usage") or {}
        return ChatResponse(
            blocks,
            "tool_use" if raw_calls else "end_turn",
            Usage(usage_data.get("prompt_tokens", 0), usage_data.get("completion_tokens", 0)),
            data.get("model", self.model),
        )

    async def chat_stream(
        self,
        req: ChatRequest,
        *,
        on_text_delta: Callable[[str], Awaitable[None]] | None = None,
    ) -> ChatResponse:
        headers = self._headers()
        payload = self._payload(req, stream=True)
        text_chunks: list[str] = []
        tool_acc: dict[int, dict[str, Any]] = {}
        prompt_tokens = 0
        completion_tokens = 0
        model_name = self.model
        try:
            async with httpx.AsyncClient(timeout=req.timeout_s) as client:
                async with client.stream(
                    "POST",
                    self._url("chat/completions"),
                    headers=headers,
                    json=payload,
                ) as response:
                    if response.is_error:
                        body = (await response.aread()).decode("utf-8", errors="replace")
                        _raise_for_error_status(response.status_code, body)
                    async for chunk in _iter_sse_events(response):
                        if chunk.get("model"):
                            model_name = str(chunk["model"])
                        usage_data = chunk.get("usage")
                        if isinstance(usage_data, dict):
                            prompt_tokens = int(usage_data.get("prompt_tokens", prompt_tokens))
                            completion_tokens = int(
                                usage_data.get("completion_tokens", completion_tokens)
                            )
                        choices = chunk.get("choices") or []
                        if not choices:
                            continue
                        delta = choices[0].get("delta") or {}
                        piece = delta.get("content")
                        if isinstance(piece, str) and piece:
                            text_chunks.append(piece)
                            if on_text_delta is not None:
                                await on_text_delta(piece)
                        for tc in delta.get("tool_calls") or []:
                            idx = int(tc.get("index", 0))
                            entry = tool_acc.setdefault(
                                idx, {"id": "", "name": "", "arguments": []}
                            )
                            if tc.get("id"):
                                entry["id"] = str(tc["id"])
                            fn = tc.get("function") or {}
                            if fn.get("name"):
                                entry["name"] += str(fn["name"])
                            arg_part = fn.get("arguments")
                            if isinstance(arg_part, str):
                                entry["arguments"].append(arg_part)
        except httpx.HTTPError as exc:
            raise _connection_error(exc) from exc
        blocks: list[Block] = []
        if text_chunks:
            blocks.append(Block(type="text", text="".join(text_chunks)))
        for idx in sorted(tool_acc):
            entry = tool_acc[idx]
            raw_args = "".join(entry["arguments"])
            blocks.append(_parse_tool_call_block(entry["id"], entry["name"], raw_args))
        return ChatResponse(
            blocks,
            "tool_use" if tool_acc else "end_turn",
            Usage(prompt_tokens, completion_tokens),
            model_name,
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
