import json
import socket
from pathlib import Path
from typing import Any

import httpx
import pytest

from packages.llm_gateway.providers.anthropic import AnthropicProvider
from packages.llm_gateway.providers.openai_compat import OpenAICompatProvider
from packages.llm_gateway.registry import LLMGateway
from packages.llm_gateway.types import (
    AuthError,
    Block,
    ChatRequest,
    ContextTooLongError,
    Message,
    ProviderUnavailable,
    RateLimitError,
)


def _patch_httpx_transport(monkeypatch: pytest.MonkeyPatch, transport: httpx.MockTransport) -> None:
    real_async_client = httpx.AsyncClient

    def _client_factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = transport
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", _client_factory)


@pytest.mark.asyncio
async def test_openai_compat_serializes_plain_text_images_and_utf8_raw_arguments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured_bodies: list[dict[str, Any]] = []
    captured_raw_json: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        raw_body = request.read().decode("utf-8")
        captured_raw_json.append(raw_body)
        captured_bodies.append(json.loads(raw_body))
        return httpx.Response(
            200,
            json={
                "model": "qwen3-9b",
                "choices": [{"message": {"content": "Đã kiểm tra."}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 4},
            },
        )

    _patch_httpx_transport(monkeypatch, httpx.MockTransport(handler))
    provider = OpenAICompatProvider(base_url="http://127.0.0.1:8080/v1", model="qwen3-9b")

    raw_vietnamese_args = '{"query":  "Nguyễn Văn Ánh", "note": "phép năm"}'
    req = ChatRequest(
        messages=[
            Message("system", [Block("text", text="line1"), Block("text", text="line2")]),
            Message("user", [Block("text", text="Tra phép"), Block("text", text="năm 2026")]),
            Message(
                "assistant",
                [
                    Block(
                        "tool_use",
                        tool_use_id="call_1",
                        name="search_employees",
                        input={"query": "ignored"},
                        raw_arguments=raw_vietnamese_args,
                    )
                ],
            ),
            Message("user", [Block("tool_result", tool_use_id="call_1", text='{"ok": true}')]),
            Message(
                "user",
                [
                    Block("text", text="Ảnh đính kèm"),
                    Block("image", data=b"\x89PNG"),
                ],
            ),
        ]
    )
    resp = await provider.chat(req)
    assert resp.content[0].text == "Đã kiểm tra."

    sent = captured_bodies[0]["messages"]
    assert sent[0] == {"role": "system", "content": "line1\nline2"}
    assert sent[1] == {"role": "user", "content": "Tra phép\nnăm 2026"}
    assert "content" not in sent[2]
    assert sent[2]["tool_calls"][0]["function"]["arguments"] == raw_vietnamese_args
    assert sent[3] == {"role": "tool", "tool_call_id": "call_1", "content": '{"ok": true}'}
    assert isinstance(sent[4]["content"], list)
    assert sent[4]["content"][0] == {"type": "text", "text": "Ảnh đính kèm"}
    assert sent[4]["content"][1]["type"] == "image_url"

    req_fallback_utf8 = ChatRequest(
        messages=[
            Message(
                "assistant",
                [
                    Block(
                        "tool_use",
                        tool_use_id="call_2",
                        name="search_employees",
                        input={"query": "Trần Thị Minh Châu"},
                    )
                ],
            )
        ]
    )
    await provider.chat(req_fallback_utf8)
    assert (
        "Trần Thị Minh Châu"
        in captured_bodies[1]["messages"][0]["tool_calls"][0]["function"]["arguments"]
    )


@pytest.mark.asyncio
async def test_openai_compat_roundtrip_and_malformed_tool_arguments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw_utf8 = '{"employee_code":"NV01","reason": "Nghỉ phép năm — hỗ trợ"}'
    turn = 0
    seen_payloads: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal turn
        turn += 1
        seen_payloads.append(json.loads(request.read().decode("utf-8")))
        if turn == 1:
            return httpx.Response(
                200,
                json={
                    "model": "qwen3-9b",
                    "choices": [
                        {
                            "message": {
                                "tool_calls": [
                                    {
                                        "id": "call_utf8",
                                        "function": {
                                            "name": "get_leave_balance",
                                            "arguments": raw_utf8,
                                        },
                                    },
                                    {
                                        "id": "call_bad",
                                        "function": {
                                            "name": "get_leave_balance",
                                            "arguments": '{"employee_code": "NV01"',
                                        },
                                    },
                                    {
                                        "id": "call_list",
                                        "function": {
                                            "name": "get_leave_balance",
                                            "arguments": '["not", "a", "dict"]',
                                        },
                                    },
                                ]
                            }
                        }
                    ],
                },
            )
        return httpx.Response(
            200,
            json={"model": "qwen3-9b", "choices": [{"message": {"content": "Xong"}}]},
        )

    _patch_httpx_transport(monkeypatch, httpx.MockTransport(handler))
    provider = OpenAICompatProvider(base_url="http://127.0.0.1:8080/v1", model="qwen3-9b")

    first = await provider.chat(ChatRequest(messages=[Message("user", [Block("text", text="Hi")])]))
    assert first.stop_reason == "tool_use"
    assert first.content[0].raw_arguments == raw_utf8
    assert first.content[0].input == {"employee_code": "NV01", "reason": "Nghỉ phép năm — hỗ trợ"}
    assert first.content[1].input == {}
    assert first.content[1].raw_arguments == '{"employee_code": "NV01"'
    assert first.content[2].input == {}
    assert first.content[2].raw_arguments == '["not", "a", "dict"]'

    await provider.chat(
        ChatRequest(
            messages=[
                Message("user", [Block("text", text="Hi")]),
                Message("assistant", [first.content[0]]),
                Message("user", [Block("tool_result", tool_use_id="call_utf8", text="{}")]),
            ]
        )
    )
    assert seen_payloads[1]["messages"][1]["tool_calls"][0]["function"]["arguments"] == raw_utf8


@pytest.mark.asyncio
async def test_openai_compat_chat_stream_assembles_text_tools_and_usage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sse_lines = [
        'data: {"model":"qwen3-9b","choices":[{"delta":{"content":"Xin "}}]}\n\n',
        'data: {"choices":[{"delta":{"content":"chào"}}]}\n\n',
        (
            'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"c0",'
            '"function":{"name":"search_employees","arguments":"{\\"query\\": \\""}}]}}]}\n\n'
        ),
        (
            'data: {"choices":[{"delta":{"tool_calls":[{"index":1,"id":"c1",'
            '"function":{"name":"get_leave_balance","arguments":"{\\"employee_code\\":\\"NV02\\"}"}}]}}]}\n\n'
        ),
        (
            'data: {"choices":[{"delta":{"tool_calls":[{"index":0,'
            '"function":{"arguments":"Nguyễn Văn A\\"}"}}]}}]}\n\n'
        ),
        'data: {"choices":[],"usage":{"prompt_tokens":42,"completion_tokens":17}}\n\n',
        "data: [DONE]\n\n",
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.read().decode("utf-8"))
        assert body["stream"] is True
        assert body["stream_options"] == {"include_usage": True}
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content="".join(sse_lines).encode("utf-8"),
        )

    _patch_httpx_transport(monkeypatch, httpx.MockTransport(handler))
    provider = OpenAICompatProvider(base_url="http://127.0.0.1:8080/v1", model="qwen3-9b")
    deltas: list[str] = []

    async def on_delta(piece: str) -> None:
        deltas.append(piece)

    resp = await provider.chat_stream(
        ChatRequest(messages=[Message("user", [Block("text", text="Tìm nhân viên")])]),
        on_text_delta=on_delta,
    )
    assert deltas == ["Xin ", "chào"]
    assert resp.stop_reason == "tool_use"
    assert resp.model == "qwen3-9b"
    assert resp.usage.input_tokens == 42
    assert resp.usage.output_tokens == 17
    assert resp.content[0].type == "text"
    assert resp.content[0].text == "Xin chào"
    assert resp.content[1].name == "search_employees"
    assert resp.content[1].input == {"query": "Nguyễn Văn A"}
    assert resp.content[1].raw_arguments == '{"query": "Nguyễn Văn A"}'
    assert resp.content[2].name == "get_leave_balance"
    assert resp.content[2].input == {"employee_code": "NV02"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status_code", "body", "exc_type"),
    [
        (401, "unauthorized", AuthError),
        (429, "rate limit", RateLimitError),
        (400, "maximum context length exceeded", ContextTooLongError),
    ],
)
async def test_openai_compat_chat_stream_maps_http_errors(
    monkeypatch: pytest.MonkeyPatch,
    status_code: int,
    body: str,
    exc_type: type[Exception],
) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, text=body)

    _patch_httpx_transport(monkeypatch, httpx.MockTransport(handler))
    provider = OpenAICompatProvider(base_url="http://127.0.0.1:8080/v1", model="qwen3-9b")
    with pytest.raises(exc_type):
        await provider.chat_stream(
            ChatRequest(messages=[Message("user", [Block("text", text="hi")])])
        )


@pytest.mark.asyncio
async def test_openai_compat_reports_dns_failure_without_exposing_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(
            "Could not connect to https://private-resource.example/v1", request=request
        ) from socket.gaierror(socket.EAI_NONAME, "name not known")

    _patch_httpx_transport(monkeypatch, httpx.MockTransport(handler))
    provider = OpenAICompatProvider(
        base_url="https://private-resource.example/v1", model="test-model"
    )
    with pytest.raises(ProviderUnavailable, match="hostname could not be resolved") as error:
        await provider.chat(ChatRequest(messages=[Message("user", [Block("text", text="Hi")])]))

    assert "private-resource.example" not in str(error.value)
    assert "check the endpoint setting and DNS" in str(error.value)


@pytest.mark.asyncio
async def test_registry_chat_stream_falls_back_to_fake_and_emits_delta(tmp_path: Path) -> None:
    config = tmp_path / "llm.yaml"
    config.write_text(
        "profiles:\n"
        "  local:\n"
        "    provider: fake\n"
        "    model: fake-model\n"
        "    data_policy: local_only\n",
        encoding="utf-8",
    )
    gateway = LLMGateway(str(config), sensitive_data_local_only=True)
    deltas: list[str] = []

    async def on_delta(piece: str) -> None:
        deltas.append(piece)

    resp = await gateway.chat_stream(
        "local",
        ChatRequest(messages=[Message("user", [Block("text", text="Chào")])]),
        on_text_delta=on_delta,
    )
    assert resp.content[0].text == "LLM Gateway đang chạy ở chế độ giả lập."
    assert deltas == ["LLM Gateway đang chạy ở chế độ giả lập."]


@pytest.mark.asyncio
async def test_anthropic_provider_sets_is_error_on_tool_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.read().decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "model": "claude-test",
                "stop_reason": "end_turn",
                "content": [{"type": "text", "text": "OK"}],
                "usage": {"input_tokens": 5, "output_tokens": 2},
            },
        )

    _patch_httpx_transport(monkeypatch, httpx.MockTransport(handler))
    provider = AnthropicProvider(model="claude-test", api_key="secret")
    await provider.chat(
        ChatRequest(
            messages=[
                Message(
                    "user",
                    [
                        Block("tool_result", tool_use_id="t1", text="bad", is_error=True),
                        Block("tool_result", tool_use_id="t2", text="ok", is_error=False),
                    ],
                )
            ]
        )
    )
    content = captured[0]["messages"][0]["content"]
    assert content[0]["is_error"] is True
    assert "is_error" not in content[1]
