import asyncio
import json
from collections.abc import Awaitable, Callable
from datetime import date
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest

from apps.agent_runtime import hr_tools
from apps.agent_runtime.context import SenderContext
from apps.agent_runtime.loop import (
    AgentConfig,
    AgentEvent,
    SessionStore,
    TextDeltaEvent,
    ToolEndEvent,
    ToolStartEvent,
    TurnEndEvent,
    TurnStartEvent,
    run_agent_turn,
)
from packages.llm_gateway import Block, ChatRequest, ChatResponse, LLMGateway, Message, ToolSpec
from packages.llm_gateway.providers.fake import FakeProvider
from packages.llm_gateway.types import Capabilities, HealthStatus, Usage


def _make_gateway(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, provider: Any) -> LLMGateway:
    cfg = tmp_path / "llm.yaml"
    cfg.write_text(
        "profiles:\n  agent_main:\n    provider: fake\n    data_policy: local_only\n",
        encoding="utf-8",
    )
    gateway = LLMGateway(str(cfg), sensitive_data_local_only=True)
    monkeypatch.setattr(gateway, "_provider", lambda _cfg: provider)
    return gateway


@pytest.mark.asyncio
async def test_hr_tools_keeps_browser_tools_and_names_invalid_fields() -> None:
    names = {t.name for t in hr_tools.TOOLS}
    assert "browser_read" in names
    assert "browser_operate" in names
    assert hr_tools.TOOL_PERMISSIONS["browser_read"] == "desktop.web.operate"
    assert hr_tools.TOOL_PERMISSIONS["browser_operate"] == "desktop.web.operate"
    assert hasattr(hr_tools, "BROWSER_READ")
    assert hasattr(hr_tools, "BROWSER_OPERATE")

    # Both arguments are optional: omitted, the tool targets the sender for the current year.
    assert await hr_tools.validate_tool_arguments("get_leave_balance", {}) == {}
    assert await hr_tools.validate_tool_arguments("list_leave_requests", {"limit": 5}) == {
        "limit": 5
    }
    with pytest.raises(ValueError, match="extra_field"):
        await hr_tools.validate_tool_arguments(
            "get_leave_balance", {"employee_code": "NV01", "year": 2026, "extra_field": 1}
        )
    with pytest.raises(ValueError, match="year"):
        await hr_tools.validate_tool_arguments(
            "get_leave_balance", {"employee_code": "NV01", "year": 1990}
        )


@pytest.mark.asyncio
async def test_structured_table_tool_validates_generic_nested_query_arguments() -> None:
    valid = {
        "dataset_id": "00000000-0000-0000-0000-000000000001",
        "sheet": "Export 2026",
        "filters": [{"column": "Mã", "op": "eq", "value": "A-01"}],
        "group_by": ["Phòng ban"],
        "aggregates": [{"op": "count", "as": "Số dòng"}],
    }
    assert await hr_tools.validate_tool_arguments("analyze_structured_dataset", valid) == valid
    with pytest.raises(ValueError, match="filters"):
        await hr_tools.validate_tool_arguments(
            "analyze_structured_dataset",
            {**valid, "filters": [{"column": {"unsafe": True}, "op": "eq"}]},
        )


def test_admin_data_tool_schema_only_exposes_confirmed_aliases() -> None:
    from apps.core.app.models.configured_data_tool import ConfiguredDataTool

    tool = ConfiguredDataTool(
        name="attendance_lookup",
        description="Tra cứu dữ liệu đã xuất.",
        aliases_json={"employee_code": "Mã NV", "work_date": "Ngày"},
        enabled=True,
        created_by="00000000-0000-0000-0000-000000000001",
    )
    spec = hr_tools._configured_data_tool_spec(tool)
    assert spec.name == "data_attendance_lookup"
    column = spec.input_schema["properties"]["filters"]["items"]["properties"]["column"]
    assert column["enum"] == ["employee_code", "work_date"]
    with pytest.raises(ValueError):
        hr_tools._validate_schema_value(
            {"filters": [{"column": "salary", "op": "eq", "value": 1}]},
            spec.input_schema,
        )


@pytest.mark.asyncio
async def test_agent_loop_utf8_json_validation_recovery_and_events(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = FakeProvider(
        [
            ChatResponse(
                [
                    Block(
                        "tool_use",
                        tool_use_id="c1",
                        name="get_leave_balance",
                        input={"employee_code": "NV01", "year": 1990},
                    )
                ],
                "tool_use",
                Usage(10, 5),
            ),
            ChatResponse(
                [
                    Block(
                        "tool_use",
                        tool_use_id="c2",
                        name="get_leave_balance",
                        input={"employee_code": "NV01", "year": 2026},
                    )
                ],
                "tool_use",
                Usage(20, 8),
            ),
            ChatResponse(
                [Block("text", text="Nhân viên Nguyễn Văn Ánh còn 12 ngày phép.")],
                "end_turn",
                Usage(30, 12),
            ),
        ]
    )
    gateway = _make_gateway(tmp_path, monkeypatch, provider)
    events: list[AgentEvent] = []

    async def validate(name: str, args: dict[str, Any]) -> dict[str, Any]:
        return await hr_tools.validate_tool_arguments(name, args)

    async def execute(_name: str, args: dict[str, Any]) -> dict[str, Any]:
        return {"employee": "Nguyễn Văn Ánh", "year": args["year"], "remaining_days": 12}

    async def on_event(ev: AgentEvent) -> None:
        events.append(ev)

    result = await run_agent_turn(
        gateway,
        [hr_tools.GET_LEAVE_BALANCE],
        "Kiểm tra phép của NV01",
        execute,
        validate,
        on_event=on_event,
    )
    assert result.stopped_reason == "end_turn"
    assert result.turns == 3
    assert result.text == "Nhân viên Nguyễn Văn Ánh còn 12 ngày phép."
    assert result.usage == Usage(60, 25)

    turn1_tool_result = result.messages[2].content[0]
    assert turn1_tool_result.is_error is True
    assert turn1_tool_result.text is not None
    assert "year" in json.loads(turn1_tool_result.text)["error"]

    turn2_tool_result = result.messages[4].content[0]
    assert turn2_tool_result.is_error is False
    assert turn2_tool_result.text is not None
    assert "Nguyễn Văn Ánh" in turn2_tool_result.text
    assert json.loads(turn2_tool_result.text) == {
        "employee": "Nguyễn Văn Ánh",
        "year": 2026,
        "remaining_days": 12,
    }

    assert isinstance(events[0], TurnStartEvent)
    assert any(isinstance(e, ToolStartEvent) and e.tool_call_id == "c1" for e in events)
    assert any(
        isinstance(e, ToolEndEvent) and e.tool_call_id == "c1" and e.is_error for e in events
    )
    assert any(isinstance(e, TextDeltaEvent) and "Nguyễn Văn Ánh" in e.delta for e in events)
    assert isinstance(events[-1], TurnEndEvent)
    assert events[-1].stop_reason == "end_turn"


@pytest.mark.asyncio
async def test_agent_loop_runs_parallel_tools_concurrently_and_preserves_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = FakeProvider(
        [
            ChatResponse(
                [
                    Block("tool_use", tool_use_id="t1", name="slow_tool", input={"id": 1}),
                    Block("tool_use", tool_use_id="t2", name="fast_tool", input={"id": 2}),
                ],
                "tool_use",
            ),
            ChatResponse([Block("text", text="Hoàn tất")], "end_turn"),
        ]
    )
    gateway = _make_gateway(tmp_path, monkeypatch, provider)
    both_entered = asyncio.Event()
    active = 0

    async def validate(_name: str, args: dict[str, Any]) -> dict[str, Any]:
        return args

    async def execute(name: str, args: dict[str, Any]) -> dict[str, Any]:
        nonlocal active
        active += 1
        if active == 2:
            both_entered.set()
        await asyncio.wait_for(both_entered.wait(), timeout=1.0)
        if name == "slow_tool":
            await asyncio.sleep(0.02)
        return {"tool": name, "id": args["id"]}

    result = await run_agent_turn(
        gateway,
        [ToolSpec("slow_tool", "s", {}), ToolSpec("fast_tool", "f", {})],
        "Chạy song song",
        execute,
        validate,
        config=AgentConfig(parallel_tools=True),
    )
    assert result.stopped_reason == "end_turn"
    tool_results = result.messages[2].content
    assert [b.tool_use_id for b in tool_results] == ["t1", "t2"]
    assert json.loads(tool_results[0].text or "{}") == {"tool": "slow_tool", "id": 1}
    assert json.loads(tool_results[1].text or "{}") == {"tool": "fast_tool", "id": 2}


@pytest.mark.asyncio
async def test_agent_loop_handles_timeout_and_cancellation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class SlowStreamingProvider:
        async def chat(self, req: ChatRequest) -> ChatResponse:
            raise AssertionError("chat_stream should be called")

        async def chat_stream(
            self,
            req: ChatRequest,
            *,
            on_text_delta: Callable[[str], Awaitable[None]] | None = None,
        ) -> ChatResponse:
            await asyncio.sleep(0.2)
            return ChatResponse([Block("text", text="late")], "end_turn")

        async def health(self) -> HealthStatus:
            return HealthStatus(True)

        def capabilities(self) -> Capabilities:
            return Capabilities()

    gateway = _make_gateway(tmp_path, monkeypatch, SlowStreamingProvider())

    async def noop_val(_n: str, args: dict[str, Any]) -> dict[str, Any]:
        return args

    async def noop_exec(_n: str, _args: dict[str, Any]) -> dict[str, Any]:
        return {}

    timed_out = await run_agent_turn(
        gateway,
        [],
        "Chậm",
        noop_exec,
        noop_val,
        config=AgentConfig(turn_timeout_s=0),
    )
    assert timed_out.stopped_reason == "timeout"

    provider = FakeProvider(
        [
            ChatResponse(
                [Block("tool_use", tool_use_id="c1", name="t", input={})],
                "tool_use",
                Usage(3, 2),
            ),
            ChatResponse([Block("text", text="should not run")], "end_turn"),
        ]
    )
    gateway2 = _make_gateway(tmp_path, monkeypatch, provider)
    checks = 0

    async def is_cancelled() -> bool:
        nonlocal checks
        checks += 1
        return checks >= 2

    cancelled = await run_agent_turn(
        gateway2,
        [ToolSpec("t", "t", {})],
        "Dừng giữa chừng",
        noop_exec,
        noop_val,
        is_cancelled=is_cancelled,
    )
    assert cancelled.stopped_reason == "cancelled"
    assert cancelled.turns == 1
    assert cancelled.usage == Usage(3, 2)

    provider_max = FakeProvider(
        [
            ChatResponse([Block("tool_use", tool_use_id="m1", name="t", input={})], "tool_use"),
            ChatResponse([Block("tool_use", tool_use_id="m2", name="t", input={})], "tool_use"),
        ]
    )
    gateway3 = _make_gateway(tmp_path, monkeypatch, provider_max)
    maxed = await run_agent_turn(
        gateway3,
        [ToolSpec("t", "t", {})],
        "Quá lượt",
        noop_exec,
        noop_val,
        config=AgentConfig(max_turns=2),
    )
    assert maxed.stopped_reason == "max_turns"
    assert maxed.turns == 2


def test_session_store_ttl_and_pruning_avoids_orphan_tool_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 100.0
    monkeypatch.setattr("apps.agent_runtime.loop.time.monotonic", lambda: now)

    store = SessionStore(max_messages=4, max_chars=200, ttl_seconds=60.0)
    msgs = [
        Message("user", [Block("text", text="u1")]),
        Message("assistant", [Block("tool_use", tool_use_id="c1", name="t", input={"a": 1})]),
        Message("user", [Block("tool_result", tool_use_id="c1", text="r1")]),
        Message("assistant", [Block("text", text="a1")]),
        Message("user", [Block("text", text="u2")]),
        Message("assistant", [Block("text", text="a2")]),
    ]
    store.save(("telegram", "1", "u"), msgs)
    kept = store.get(("telegram", "1", "u"))
    assert [m.content[0].text for m in kept] == ["u2", "a2"]
    assert all(b.type != "tool_result" for b in kept[0].content)

    store_chars = SessionStore(max_messages=20, max_chars=20, ttl_seconds=60.0)
    store_chars.save(
        "k",
        [
            Message("user", [Block("text", text="1234567890")]),
            Message("assistant", [Block("text", text="1234567890")]),
            Message("user", [Block("text", text="ok")]),
            Message("assistant", [Block("text", text="yes")]),
        ],
    )
    assert [m.content[0].text for m in store_chars.get("k")] == ["ok", "yes"]

    now = 161.0
    assert store.get(("telegram", "1", "u")) == []


class _FakeJob:
    def __init__(
        self,
        job_id: str,
        user_id: str,
        *,
        platform: str = "discord",
        chat_id: int = 100,
        request_text: str = "Xin nghỉ phép",
    ) -> None:
        self.id = job_id
        self.user_id = user_id
        self.platform = platform
        self.chat_id = chat_id
        self.message_id = 1
        self.bot = "employee"
        self.request_text = request_text
        self.status = "running"
        self.started_at: Any = "claim-1"
        self.heartbeat_at: Any = "claim-1"
        self.cancel_requested = False
        self.result: dict[str, Any] | None = None
        self.error: str | None = None
        self.finished_at: Any = None


class _FakeUser:
    def __init__(self, user_id: str) -> None:
        self.id = user_id


class _FakeSession:
    def __init__(self, jobs: dict[Any, _FakeJob], users: dict[Any, _FakeUser]) -> None:
        self.jobs = jobs
        self.users = users
        self.committed = False

    async def __aenter__(self) -> "_FakeSession":
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    async def get(self, model: Any, key: Any, **_kwargs: Any) -> Any:
        name = getattr(model, "__name__", "")
        if name == "Job":
            return self.jobs.get(key)
        if name == "User":
            return self.users.get(key)
        return None

    async def commit(self) -> None:
        self.committed = True


@pytest.mark.asyncio
async def test_queue_worker_sessions_isolated_parallel_db_and_cancel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.workers import queue_worker

    queue_worker.SESSIONS = SessionStore()
    jobs = {
        "j1": _FakeJob("j1", "u1", request_text="Lượt một"),
        "j2": _FakeJob("j2", "u1", request_text="Lượt hai"),
        "j3": _FakeJob("j3", "u2", request_text="Người khác"),
        "j4": _FakeJob("j4", "u1", request_text="Hủy giữa chừng"),
    }
    users = {"u1": _FakeUser("u1"), "u2": _FakeUser("u2")}
    created_sessions: list[_FakeSession] = []
    tool_session_ids: list[int] = []
    seen_platforms: list[str | None] = []
    notified: list[tuple[str, str]] = []

    def fake_session_local() -> _FakeSession:
        sess = _FakeSession(jobs, users)
        created_sessions.append(sess)
        return sess

    async def fake_available_tools(_s: Any, _u: Any) -> list[ToolSpec]:
        return [ToolSpec("lookup", "lookup", {"type": "object", "properties": {}})]

    async def fake_validate(_n: str, args: dict[str, Any], _s: Any = None) -> dict[str, Any]:
        return args

    async def fake_execute(
        sess: Any,
        _u: Any,
        name: str,
        args: dict[str, Any],
        *,
        platform: str | None = None,
        platform_user_id: int | None = None,
        conversation: list[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        tool_session_ids.append(id(sess))
        seen_platforms.append(platform)
        if jobs["j4"].status == "running" and args.get("cancel_now"):
            jobs["j4"].cancel_requested = True
        return {"ok": True, "tool": name}

    async def fake_audit(*_a: Any, **_kw: Any) -> None:
        return None

    async def fake_notify(
        job: Any, text: str, confirm_code: str | None = None, **_kwargs: Any
    ) -> None:
        notified.append((job.id, text))

    async def fake_system_prompt() -> str:
        return "Test system prompt"

    monkeypatch.setattr(queue_worker, "SessionLocal", fake_session_local)
    monkeypatch.setattr(queue_worker, "available_tools", fake_available_tools)
    monkeypatch.setattr(queue_worker, "validate_tool_arguments", fake_validate)
    monkeypatch.setattr(queue_worker, "execute_hr_tool", fake_execute)
    monkeypatch.setattr(queue_worker, "append_audit", fake_audit)
    monkeypatch.setattr(queue_worker, "_notify", fake_notify)
    monkeypatch.setattr(queue_worker, "load_agent_system_prompt", fake_system_prompt)
    monkeypatch.setattr(
        queue_worker,
        "load_sender_context",
        AsyncMock(return_value=SenderContext(today=date(2026, 12, 16), timezone="UTC")),
    )
    # This test covers the in-memory store; the database store has its own tests.
    monkeypatch.setattr(
        queue_worker.PersistentSessionStore, "available", classmethod(lambda cls: False)
    )

    provider = FakeProvider(
        [
            ChatResponse(
                [
                    Block("tool_use", tool_use_id="a", name="lookup", input={}),
                    Block("tool_use", tool_use_id="b", name="lookup", input={}),
                ],
                "tool_use",
            ),
            ChatResponse([Block("text", text="Trả lời 1")], "end_turn"),
            ChatResponse([Block("text", text="Trả lời 2")], "end_turn"),
            ChatResponse([Block("text", text="Trả lời u2")], "end_turn"),
            ChatResponse(
                [Block("tool_use", tool_use_id="c", name="lookup", input={"cancel_now": True})],
                "tool_use",
            ),
            ChatResponse([Block("text", text="Should never run")], "end_turn"),
        ]
    )
    gateway = _make_gateway(tmp_path, monkeypatch, provider)

    await queue_worker._process("j1", gateway)
    assert len(tool_session_ids) == 2
    assert len(set(tool_session_ids)) == 2
    assert seen_platforms == ["discord", "discord"]
    assert jobs["j1"].status == "succeeded"

    await queue_worker._process("j2", gateway)
    j2_user_texts = [m.content[0].text for m in provider.requests[2].messages if m.role == "user"]
    assert "Lượt một" in j2_user_texts and "Lượt hai" in j2_user_texts

    await queue_worker._process("j3", gateway)
    j3_user_texts = [m.content[0].text for m in provider.requests[3].messages if m.role == "user"]
    assert j3_user_texts == ["Người khác"]

    saved_before_j4 = queue_worker.SESSIONS.get(("discord", "100", "u1"))
    await queue_worker._process("j4", gateway)
    assert jobs["j4"].status == "cancelled"
    assert jobs["j4"].result == {"text": "Yêu cầu đã được dừng."}
    assert notified[-1] == ("j4", "Yêu cầu đã được dừng.")
    assert len(provider.requests) == 5
    assert [m.content[0].text for m in queue_worker.SESSIONS.get(("discord", "100", "u1"))] == [
        m.content[0].text for m in saved_before_j4
    ]


@pytest.mark.asyncio
async def test_browser_guide_image_is_forwarded_as_local_only_vision_input(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    image = b"\x89PNG\r\n\x1a\nreference"
    provider = FakeProvider(
        [
            ChatResponse(
                [Block("tool_use", tool_use_id="browser-1", name="browser_read", input={})],
                "tool_use",
            ),
            ChatResponse([Block("text", text="Đã đọc hướng dẫn")], "end_turn"),
        ]
    )
    gateway = _make_gateway(tmp_path, monkeypatch, provider)

    async def execute(_name: str, _args: dict[str, Any]) -> dict[str, Any]:
        return {"browser_guide": {"domain": "hr.example.vn"}, "_llm_images": [image]}

    async def validate(_name: str, args: dict[str, Any]) -> dict[str, Any]:
        return args

    result = await run_agent_turn(
        gateway,
        [ToolSpec("browser_read", "read", {})],
        "Mở trang HR",
        execute,
        validate,
    )

    assert result.text == "Đã đọc hướng dẫn"
    image_request = provider.requests[1]
    assert image_request.require_local is True
    guide_images = [
        block.data
        for message in image_request.messages
        for block in message.content
        if block.type == "image"
    ]
    assert guide_images == [image]


@pytest.mark.asyncio
async def test_force_local_keeps_mixed_sensitive_attachments_off_cloud(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    image = b"\x89PNG\r\n\x1a\nreference"
    provider = FakeProvider(
        [
            ChatResponse(
                [Block("tool_use", tool_use_id="image-1", name="browser_read", input={})],
                "tool_use",
            ),
            ChatResponse([Block("text", text="Đã xử lý")], "end_turn"),
        ]
    )
    gateway = _make_gateway(tmp_path, monkeypatch, provider)

    await run_agent_turn(
        gateway,
        [ToolSpec("browser_read", "read", {})],
        "Mở trang và phân tích tài liệu đính kèm",
        lambda _name, _args: asyncio.sleep(0, result={"_llm_images": [image]}),
        lambda _name, args: asyncio.sleep(0, result=args),
        config=AgentConfig(images_allow_cloud=True, force_local=True),
    )

    assert provider.requests[1].require_local is True


def _patch_worker(monkeypatch: pytest.MonkeyPatch, jobs: dict, users: dict, notified: list):
    from apps.workers import queue_worker

    queue_worker.SESSIONS = SessionStore()

    async def fake_available_tools(_s: Any, _u: Any) -> list[ToolSpec]:
        return [ToolSpec("submit_leave_request", "submit", {"type": "object", "properties": {}})]

    async def fake_validate(_n: str, args: dict[str, Any], _s: Any = None) -> dict[str, Any]:
        return args

    async def fake_execute(sess: Any, _u: Any, name: str, args: dict[str, Any], **_kw: Any):
        return {"confirm_command": "/confirm NEWC2345", "days": 2}

    async def fake_notify(
        job: Any, text: str, confirm_code: str | None = None, **_kwargs: Any
    ) -> None:
        notified.append((text, confirm_code))

    monkeypatch.setattr(queue_worker, "SessionLocal", lambda: _FakeSession(jobs, users))
    monkeypatch.setattr(queue_worker, "available_tools", fake_available_tools)
    monkeypatch.setattr(queue_worker, "validate_tool_arguments", fake_validate)
    monkeypatch.setattr(queue_worker, "execute_hr_tool", fake_execute)
    monkeypatch.setattr(queue_worker, "append_audit", AsyncMock(return_value=None))
    monkeypatch.setattr(queue_worker, "_notify", fake_notify)
    monkeypatch.setattr(queue_worker, "load_agent_system_prompt", AsyncMock(return_value="Prompt"))
    monkeypatch.setattr(
        queue_worker,
        "load_sender_context",
        AsyncMock(return_value=SenderContext(today=date(2026, 12, 16), timezone="UTC")),
    )
    monkeypatch.setattr(
        queue_worker.PersistentSessionStore, "available", classmethod(lambda cls: False)
    )
    return queue_worker


@pytest.mark.asyncio
async def test_worker_retries_when_reply_reuses_an_old_confirmation_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    jobs = {"j": _FakeJob("j", "u", platform="telegram")}
    notified: list[tuple[str, str | None]] = []
    queue_worker = _patch_worker(monkeypatch, jobs, {"u": _FakeUser("u")}, notified)
    queue_worker.SESSIONS.save(
        ("telegram", "100", "u"),
        [
            Message("user", [Block("text", text="Lượt cũ: xin nghỉ")]),
            Message("assistant", [Block("text", text="Mã đơn: /confirm QLDC2345")]),
        ],
    )
    provider = FakeProvider(
        [
            # The model copies a code from an earlier message without calling the tool.
            ChatResponse([Block("text", text="Mã đơn: /confirm QLDC2345")], "end_turn"),
            ChatResponse(
                [Block("tool_use", tool_use_id="t", name="submit_leave_request", input={})],
                "tool_use",
            ),
            ChatResponse([Block("text", text="Gửi `/confirm NEWC2345` để gửi HR")], "end_turn"),
        ]
    )
    await queue_worker._process("j", _make_gateway(tmp_path, monkeypatch, provider))
    first, retry = provider.requests[0].messages, provider.requests[1].messages
    assert "QLDC2345" in [m for m in retry if m.role == "system"][0].content[0].text

    # The retry starts from this request only: the history it copied from is left out.
    def texts(messages):
        return " ".join(b.text or "" for m in messages for b in m.content)

    assert "Lượt cũ" in texts(first) and "Lượt cũ" not in texts(retry)
    assert notified == [("Gửi `/confirm NEWC2345` để gửi HR", "NEWC2345")]
    # One-time codes never stay in the saved conversation.
    saved = queue_worker.SESSIONS.get(("telegram", "100", "u"))
    texts = " ".join(b.text or "" for m in saved for b in m.content)
    assert "NEWC2345" not in texts and queue_worker.USED_CODE in texts


@pytest.mark.asyncio
async def test_worker_never_shows_a_code_no_tool_issued(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    jobs = {"j": _FakeJob("j", "u", platform="telegram")}
    notified: list[tuple[str, str | None]] = []
    queue_worker = _patch_worker(monkeypatch, jobs, {"u": _FakeUser("u")}, notified)
    provider = FakeProvider(
        [
            ChatResponse([Block("text", text="Gõ /confirm QLDC2345")], "end_turn"),
            ChatResponse([Block("text", text="Vẫn là /confirm QLDC2345")], "end_turn"),
        ]
    )
    await queue_worker._process("j", _make_gateway(tmp_path, monkeypatch, provider))
    assert notified == [(queue_worker.STALE_CODE_REPLY, None)]
    assert "QLDC2345" not in jobs["j"].result["text"]
    assert queue_worker.SESSIONS.get(("telegram", "100", "u")) == []


def test_copying_a_scrubbed_answer_counts_as_stale():
    from apps.workers import queue_worker

    copied = f"Đã soạn đơn. Gõ /confirm {queue_worker.USED_CODE}"
    assert queue_worker.stale_confirmation_codes(copied, []) == [queue_worker.USED_CODE]


def test_stale_codes_and_telegram_html():
    from apps.workers import queue_worker

    reply = "Gõ `/confirm AAAA2222` hoặc !confirm bbbb3333; mã đơn **CCCC4444**"
    assert queue_worker.stale_confirmation_codes(reply, ["AAAA2222"]) == ["BBBB3333"]
    assert queue_worker.stale_confirmation_codes("Không có mã", []) == []
    html = queue_worker.telegram_html("## Đơn\n**Mã**: `/confirm AAAA2222` <x> & y")
    assert html == "<b>Đơn</b>\n<b>Mã</b>: <code>/confirm AAAA2222</code> &lt;x&gt; &amp; y"


def test_repeated_question_drops_the_old_turn_from_history():
    from apps.workers.queue_worker import drop_repeated_question

    def msg(role, text, kind="text"):
        return Message(role, [Block(kind, text=text)])

    history = [
        msg("user", "Tôi còn bao nhiêu ngày phép?"),
        Message(
            "assistant",
            [Block("tool_use", tool_use_id="t", name="get_leave_balance", input={})],
        ),
        msg("user", "{}", "tool_result"),
        msg("assistant", "Còn 10 ngày, 1 đơn đang chờ"),
        msg("user", "Cảm ơn"),
        msg("assistant", "Không có gì"),
    ]
    kept = drop_repeated_question(history, "  tôi còn bao nhiêu NGÀY phép? ")
    assert [m.content[0].text for m in kept] == ["Cảm ơn", "Không có gì"]
    assert drop_repeated_question(history, "Câu khác") == history


def test_saved_history_keeps_questions_and_shortens_old_tool_results() -> None:
    from apps.agent_runtime.loop import compact_history, trim_history

    passage = "Đoạn sổ tay " * 400  # ~4.800 ký tự như một lượt tra tài liệu
    turns: list[Message] = []
    for i in range(6):
        turns += [
            Message("user", [Block("text", text=f"Câu hỏi {i}")]),
            Message(
                "assistant",
                [Block("tool_use", tool_use_id=f"c{i}", name="search_documents", input={})],
            ),
            Message("user", [Block("tool_result", tool_use_id=f"c{i}", text=passage)]),
            Message("assistant", [Block("text", text=f"Trả lời {i} " * 50)]),
        ]
    short = compact_history(turns)
    result = short[2].content[0]
    assert len(result.text) < 600
    assert "search_documents" in result.text and result.tool_use_id == "c0"
    # The original messages are left untouched for the running turn.
    assert turns[2].content[0].text == passage

    kept = trim_history(turns, max_messages=40, max_chars=20_000)
    questions = [m.content[0].text for m in kept if m.content[0].type == "text"]
    assert "Câu hỏi 0" in questions and "Câu hỏi 5" in questions


def test_reset_request_matches_only_whole_message() -> None:
    from apps.workers.queue_worker import is_reset_request

    assert is_reset_request("/new")
    assert is_reset_request("  Bắt đầu lại! ")
    assert is_reset_request("!NEW")
    assert not is_reset_request("bắt đầu lại từ ngày 21/12 cho em nghỉ")
    assert not is_reset_request("Quy định đi muộn thế nào?")


async def test_a_hung_model_call_is_retried_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = []

    class HangsOnceProvider:
        async def chat(self, req: ChatRequest) -> ChatResponse:
            raise AssertionError("chat_stream should be called")

        async def chat_stream(
            self,
            req: ChatRequest,
            *,
            on_text_delta: Callable[[str], Awaitable[None]] | None = None,
        ) -> ChatResponse:
            calls.append(1)
            if len(calls) == 1:
                await asyncio.sleep(5)
            return ChatResponse([Block("text", text="Xong")], "end_turn")

        async def health(self) -> HealthStatus:
            return HealthStatus(True)

        def capabilities(self) -> Capabilities:
            return Capabilities()

    gateway = _make_gateway(tmp_path, monkeypatch, HangsOnceProvider())

    async def noop_val(_n: str, args: dict[str, Any]) -> dict[str, Any]:
        return args

    async def noop_exec(_n: str, _args: dict[str, Any]) -> dict[str, Any]:
        return {}

    result = await run_agent_turn(
        gateway, [], "Chậm", noop_exec, noop_val, config=AgentConfig(turn_timeout_s=1)
    )
    assert result.stopped_reason == "end_turn" and result.text == "Xong"
    assert len(calls) == 2
