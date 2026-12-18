from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from apps.core.app.models.jobs import Job
from apps.core.app.services.job_queue import queue_position
from apps.telegram_gateway.job_api import ack_text, format_job_status
from apps.workers import queue_worker


def test_split_chat_message_preserves_words_paragraphs_and_code_fences() -> None:
    paragraphs = [
        f"## Mục {idx}: Quy định chấm công và nghỉ phép\n"
        + ("Nhân sự chấm công đầy đủ sáng và chiều theo quy chế công ty. " * 6)
        for idx in range(1, 16)
    ]
    long_text = "\n\n".join(paragraphs)
    assert len(long_text) > 5500

    chunks = queue_worker.split_chat_message(long_text, 1900)
    assert len(chunks) >= 4
    assert all(0 < len(chunk) <= 1900 for chunk in chunks)
    # Rejoining normalized whitespace recovers every paragraph without losing text.
    rejoined = "\n\n".join(chunks)
    for idx in range(1, 16):
        assert f"## Mục {idx}: Quy định chấm công và nghỉ phép" in rejoined

    fenced = "Hướng dẫn:\n```text\n" + ("dong quy dinh chi tiet\n" * 120) + "```\nHết."
    fenced_chunks = queue_worker.split_chat_message(fenced, 800)
    assert len(fenced_chunks) >= 4
    assert all(len(chunk) <= 800 for chunk in fenced_chunks)
    # Every chunk has balanced code fences so Discord Markdown renders cleanly.
    assert all(chunk.count("```") % 2 == 0 for chunk in fenced_chunks)


@pytest.mark.asyncio
async def test_notify_discord_splits_long_reply_and_attaches_buttons_on_last_chunk(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"id": str(len(sent))})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        queue_worker.httpx,
        "AsyncClient",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs),
    )
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "bot-token")

    sections = [
        f"Điều {i}: Nội dung quy định chấm công chi tiết cho nhân sự công ty.\n"
        + ("Chi tiết áp dụng cho nhân sự chính thức và thực tập sinh. " * 6)
        for i in range(1, 15)
    ]
    full_reply = "\n\n".join(sections) + "\n\nGửi /confirm ABCD2345 để xác nhận."
    assert len(full_reply) > 5000

    job = type(
        "J",
        (),
        {"platform": "discord", "bot": "employee", "chat_id": 77, "message_id": 99},
    )()
    await queue_worker._notify(job, full_reply, "ABCD2345")  # type: ignore[arg-type]

    assert len(sent) >= 3
    assert all(len(msg["content"]) <= 1900 for msg in sent)
    assert "message_reference" in sent[0]
    assert all("message_reference" not in msg for msg in sent[1:])
    assert all("components" not in msg for msg in sent[:-1])
    assert "components" in sent[-1]
    combined = "\n".join(msg["content"] for msg in sent)
    assert "Điều 1:" in combined
    assert "Điều 14:" in combined
    assert "ABCD2345" in combined


def test_ack_text_and_status_show_queue_order_number() -> None:
    first = ack_text({"id": "0c48bd82-b251-4cab-ab5c-e3b81cc90d23", "queue_position": 1})
    assert "#1" in first
    assert "0c48bd82" not in first

    fifth = ack_text({"id": "0c48bd82-b251-4cab-ab5c-e3b81cc90d23", "queue_position": 5})
    assert "#5" in fifth
    assert "4 yêu cầu trước anh/chị" in fifth
    assert "0c48bd82" not in fifth

    fifth_dm = ack_text(
        {"id": "0c48bd82-b251-4cab-ab5c-e3b81cc90d23", "queue_position": 5}, via_dm=True
    )
    assert "#5" in fifth_dm
    assert "4 yêu cầu trước anh/chị" in fifth_dm
    assert "(DM)" in fifth_dm

    status_text = format_job_status(
        {
            "running": None,
            "queued": [{"id": "0c48bd82-b251-4cab-ab5c-e3b81cc90d23", "queue_position": 5}],
            "recent": [],
        }
    )
    assert "#5" in status_text
    assert "4 yêu cầu trước anh/chị" in status_text


@pytest.mark.asyncio
async def test_queue_position_counts_running_and_queued_jobs_ahead() -> None:
    captured_sql: list[str] = []

    class _FakeSession:
        def __init__(self, ahead_count: int) -> None:
            self._ahead_count = ahead_count

        async def scalar(self, stmt: Any) -> int:
            captured_sql.append(str(stmt))
            return self._ahead_count

    job = Job(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        platform="discord",
        chat_id=1,
        message_id=2,
        bot="employee",
        request_text="test",
        status="queued",
        priority=0,
        attempts=0,
        cancel_requested=False,
        enqueued_at=datetime.now(UTC),
    )

    pos = await queue_position(_FakeSession(4), job)  # type: ignore[arg-type]
    assert pos == 5
    assert "jobs.status = :status_1" in captured_sql[0]
    assert "jobs.status = :status_2" in captured_sql[0]

    job.status = "running"
    assert await queue_position(_FakeSession(0), job) is None  # type: ignore[arg-type]


def test_dedupe_repeated_lines_collapses_stuttered_bullets_and_preserves_code_and_tables() -> None:
    stuttered = "\n".join(
        [
            "Cần xác nhận:",
            "- Các điểm cần CEO chốt xem tại Các điểm chính sách cần CEO A-STAR X xác nhận.",
            "- Các điểm cần CEO chốt xem tại Các điểm chính sách cần CEO A-STAR X xác nhận.",
            "- Các điểm cần CEO chốt xem tại Các điểm chính sách cần CEO A-STAR X xác nhận.",
            "",
            "---",
            "| Cột A | Cột B |",
            "|---|---|",
            "| 1 | 2 |",
            "",
            "```text",
            "line_same",
            "line_same",
            "```",
        ]
    )
    cleaned = queue_worker.dedupe_repeated_lines(stuttered)
    assert cleaned.count("Các điểm cần CEO chốt xem tại") == 1
    assert "|---|---|" in cleaned
    assert cleaned.count("line_same") == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("platform", ["telegram", "discord"])
async def test_notify_long_reply_puts_feedback_buttons_on_last_chunk_only(
    monkeypatch: pytest.MonkeyPatch, platform: str
) -> None:
    sent: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"ok": True, "id": "1"})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        queue_worker.httpx,
        "AsyncClient",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs),
    )
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "bot-token")
    monkeypatch.setenv("TELEGRAM_EMP_BOT_TOKEN", "123:tg-token")

    reply = "\n\n".join(f"Mục {i}: " + ("nội dung chính sách nhân sự. " * 12) for i in range(20))
    job = type(
        "J",
        (),
        {
            "id": uuid.UUID(int=7),
            "platform": platform,
            "bot": "employee",
            "chat_id": 77,
            "message_id": 99,
        },
    )()
    await queue_worker._notify(job, reply, feedback=True)  # type: ignore[arg-type]

    key = "reply_markup" if platform == "telegram" else "components"
    assert len(sent) >= 2
    assert all(key not in msg for msg in sent[:-1])
    assert key in sent[-1]
    assert "fb:up:" in json.dumps(sent[-1], ensure_ascii=False)
