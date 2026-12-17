"""Live replies: a placeholder that shows progress and becomes the answer."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest

from apps.workers import live_reply, queue_worker
from apps.workers.live_reply import LiveReply, preview_text


def _recorder(calls: list[tuple[str, str, dict[str, Any]]], *, fail_edit: bool = False):
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        calls.append((request.method, request.url.path, body))
        if fail_edit and ("editMessageText" in request.url.path or request.method == "PATCH"):
            return httpx.Response(400, json={"ok": False, "description": "message gone"})
        if "telegram" in request.url.host:
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 555}})
        return httpx.Response(200, json={"id": "555"})

    return handler


def test_tool_status_reads_like_a_person() -> None:
    assert live_reply.tool_status("search_knowledge") == "đang tra tài liệu công ty"
    assert live_reply.tool_status("get_leave_balance") == "đang xem số dư phép"
    assert live_reply.tool_status("submit_leave_request") == "đang soạn đơn nghỉ"
    assert live_reply.tool_status("unknown_tool") == "đang xử lý"


def test_preview_hides_unchecked_codes_and_shows_steps() -> None:
    assert preview_text("telegram", None, "") == live_reply.PLACEHOLDER
    assert preview_text("telegram", "đang tra tài liệu công ty", "") == (
        "⏳ Em đang tra tài liệu công ty…"
    )
    shown = preview_text("discord", None, "Bấm /confirm ABCD2345 để gửi")
    assert "ABCD2345" not in shown and shown.endswith(live_reply.TYPING_MARK)
    long = preview_text("discord", None, "x" * 5000)
    assert len(long) < 1900


@pytest.mark.asyncio
async def test_live_reply_edits_placeholder_with_throttling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(live_reply._MIN_EDIT_SECONDS, "telegram", 0.05)
    calls: list[tuple[str, str, dict[str, Any]]] = []
    async with httpx.AsyncClient(transport=httpx.MockTransport(_recorder(calls))) as client:
        live = LiveReply(client, platform="telegram", token="t", chat_id=1, reply_to=9)
        await live.start()
        assert live.message_id == 555
        assert calls[0][2]["text"] == live_reply.PLACEHOLDER
        assert calls[0][2]["reply_to_message_id"] == 9

        live.on_tool("search_knowledge")
        await asyncio.sleep(0.1)
        for piece in ["Theo ", "sổ tay, ", "đi muộn ", "tối đa 3 lần."]:
            live.on_text(piece)  # bursts are coalesced into one edit
        await asyncio.sleep(0.15)
        await live.close()

    edits = [body["text"] for _, path, body in calls if path.endswith("editMessageText")]
    assert edits[0] == "⏳ Em đang tra tài liệu công ty…"
    assert edits[-1].startswith("Theo sổ tay, đi muộn")
    assert len(edits) <= 3


@pytest.mark.asyncio
async def test_notify_turns_placeholder_into_answer_with_buttons(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, str, dict[str, Any]]] = []
    real_client = httpx.AsyncClient
    transport = httpx.MockTransport(_recorder(calls))
    monkeypatch.setattr(
        queue_worker.httpx, "AsyncClient", lambda **kw: real_client(transport=transport, **kw)
    )
    monkeypatch.setenv("TELEGRAM_EMP_BOT_TOKEN", "t")
    job = type(
        "J", (), {"platform": "telegram", "bot": "employee", "chat_id": 1, "message_id": 9}
    )()
    async with real_client(transport=transport) as client:
        live = await queue_worker._start_live_reply(client, "telegram", "employee", 1, 9)
        assert live is not None
        await live.close()
        await queue_worker._notify(  # type: ignore[arg-type]
            job, "Đơn nghỉ đã soạn. Bấm **Xác nhận**.", "ABCD2345", live=live
        )

    sends = [b for _, p, b in calls if p.endswith("sendMessage")]
    edits = [b for _, p, b in calls if p.endswith("editMessageText")]
    assert len(sends) == 1  # only the placeholder; the answer replaced it
    assert edits[-1]["parse_mode"] == "HTML" and "<b>Xác nhận</b>" in edits[-1]["text"]
    assert edits[-1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"].endswith(
        "ABCD2345"
    )


@pytest.mark.asyncio
async def test_notify_sends_new_message_when_edit_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, str, dict[str, Any]]] = []
    real_client = httpx.AsyncClient
    transport = httpx.MockTransport(_recorder(calls, fail_edit=True))
    monkeypatch.setattr(
        queue_worker.httpx, "AsyncClient", lambda **kw: real_client(transport=transport, **kw)
    )
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "d")
    job = type(
        "J", (), {"platform": "discord", "bot": "employee", "chat_id": 7, "message_id": 9}
    )()
    async with real_client(transport=transport) as client:
        live = await queue_worker._start_live_reply(client, "discord", "employee", 7, 9)
        await live.close()  # type: ignore[union-attr]
        await queue_worker._notify(job, "Câu trả lời", live=live)  # type: ignore[arg-type]

    posts = [b for m, p, b in calls if m == "POST"]
    assert posts[-1]["content"] == "Câu trả lời"


@pytest.mark.asyncio
async def test_live_reply_disabled_by_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LIVE_REPLY_ENABLED", "false")
    monkeypatch.setenv("TELEGRAM_EMP_BOT_TOKEN", "t")
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(500))
    ) as client:
        assert await queue_worker._start_live_reply(client, "telegram", "employee", 1, 9) is None


def test_gateway_skips_receipt_only_when_the_worker_starts_now(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from apps.telegram_gateway.job_api import needs_ack

    assert not needs_ack({"queue_position": 1})
    assert needs_ack({"queue_position": 3})
    monkeypatch.setenv("LIVE_REPLY_ENABLED", "false")
    assert needs_ack({"queue_position": 1})
