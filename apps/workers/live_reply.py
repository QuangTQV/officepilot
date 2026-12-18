"""Show the answer while it is being written.

The worker posts a short "đang xử lý" message as soon as it picks up a job, edits it with
what the assistant is doing (looking up documents, drafting...) and with the text as it
streams in, then turns it into the final answer. Edits are throttled to stay inside the
Telegram and Discord rate limits; any failure only costs the preview, never the answer,
which is then delivered as a normal new message.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from typing import Any

import httpx

logger = logging.getLogger(__name__)

PLACEHOLDER = "⏳ Em đang xử lý yêu cầu…"
TYPING_MARK = " ▌"
# Codes shown before the worker has checked them may be stale copies from the history.
_CODE_IN_DRAFT = re.compile(r"([/!]confirm\W{0,3})[A-HJ-NP-Z2-9]{8}\b", re.IGNORECASE)
_MIN_EDIT_SECONDS = {"telegram": 1.2, "discord": 1.5}
_PREVIEW_CHARS = {"telegram": 3500, "discord": 1800}

# Tools that only draft something must not sound as if it was already sent.
TOOL_STATUS = {
    "get_usage_help": "đang xem hướng dẫn sử dụng",
    "edit_spreadsheet": "đang chuẩn bị sửa file Excel",
    "transform_pdf": "đang chuẩn bị xử lý PDF",
    "list_printers": "đang xem danh sách máy in",
    "print_document": "đang chuẩn bị lệnh in",
    "search_knowledge": "đang tra tài liệu công ty",
    "search_wiki": "đang tra Wiki HR",
    "submit_leave_request": "đang soạn đơn nghỉ",
    "report_attendance_exception": "đang soạn bản báo đi muộn, vắng mặt",
    "request_hr_handoff": "đang soạn yêu cầu chuyển HR",
    "request_profile_update": "đang soạn yêu cầu sửa thông tin",
    "register_parking": "đang soạn đăng ký gửi xe",
    "request_hr_document": "đang soạn yêu cầu giấy tờ",
    "cancel_my_request": "đang chuẩn bị hủy yêu cầu",
    "send_announcement": "đang soạn thông báo",
    "announce_company_event": "đang soạn thông báo sự kiện",
    "draft_document": "đang soạn giấy tờ",
    "browser_operate": "đang chuẩn bị thao tác trên web",
    "schedule_reminder": "đang chuẩn bị lời nhắc",
    "reply_hr_handoff": "đang soạn câu trả lời",
    "mark_recurring_task_done": "đang chuẩn bị đánh dấu việc",
}


def live_replies_enabled() -> bool:
    return os.getenv("LIVE_REPLY_ENABLED", "true").strip().lower() not in {"0", "false", "no"}


def tool_status(name: str) -> str:
    if name in TOOL_STATUS:
        return TOOL_STATUS[name]
    from apps.core.app.services.tool_catalog import TOOL_INFO

    info = TOOL_INFO.get(name)
    if info is None or not info.label:
        return "đang xử lý"
    return "đang " + info.label[0].lower() + info.label[1:].lower()


def preview_text(platform: str, status: str | None, draft: str) -> str:
    """What the placeholder shows right now: the draft so far, else the current step."""
    draft = _CODE_IN_DRAFT.sub(lambda m: m.group(1) + "…", draft.strip())
    if draft:
        from apps.workers.queue_worker import format_tables, without_internal_paths

        draft = format_tables(without_internal_paths(draft))
        limit = _PREVIEW_CHARS.get(platform, 1800)
        if len(draft) > limit:
            draft = draft[:limit].rstrip() + " …"
        return draft + TYPING_MARK
    if status:
        return f"⏳ Em {status}…"
    return PLACEHOLDER


class LiveReply:
    """One placeholder message per job, edited as the answer takes shape."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        platform: str,
        token: str,
        chat_id: Any,
        reply_to: Any = None,
    ) -> None:
        self.client = client
        self.platform = platform
        self.token = token
        self.chat_id = chat_id
        self.reply_to = reply_to
        self.message_id: Any = None
        self._status: str | None = None
        self._draft = ""
        self._shown = ""
        self._last_edit = 0.0
        self._pending: asyncio.Task[None] | None = None
        self._closed = False

    # -- Telegram / Discord calls -------------------------------------------------
    async def _send(self, text: str) -> Any:
        if self.platform == "telegram":
            body: dict[str, Any] = {"chat_id": self.chat_id, "text": text}
            if self.reply_to is not None:
                body["reply_to_message_id"] = self.reply_to
            resp = await self.client.post(
                f"https://api.telegram.org/bot{self.token}/sendMessage", json=body
            )
            if resp.is_success:
                return resp.json().get("result", {}).get("message_id")
            return None
        body = {"content": text}
        if self.reply_to is not None:
            body["message_reference"] = {
                "message_id": str(self.reply_to),
                "fail_if_not_exists": False,
            }
        resp = await self.client.post(
            f"https://discord.com/api/v10/channels/{self.chat_id}/messages",
            headers={"Authorization": f"Bot {self.token}"},
            json=body,
        )
        if resp.is_success:
            return resp.json().get("id")
        return None

    async def edit(
        self, text: str, extra: dict[str, Any] | None = None, *, plain_text: str | None = None
    ) -> bool:
        """Replace the placeholder text; True when the platform accepted it."""
        if self.message_id is None:
            return False
        extra = extra or {}
        try:
            if self.platform == "telegram":
                body = {"chat_id": self.chat_id, "message_id": self.message_id, "text": text}
                resp = await self.client.post(
                    f"https://api.telegram.org/bot{self.token}/editMessageText",
                    json={**body, **extra},
                )
                if resp.status_code == 400 and "not modified" in resp.text:
                    return True
                if resp.status_code == 400 and extra.get("parse_mode"):
                    # Formatting Telegram rejects must not cost the user the answer.
                    plain = {k: v for k, v in extra.items() if k != "parse_mode"}
                    resp = await self.client.post(
                        f"https://api.telegram.org/bot{self.token}/editMessageText",
                        json={**body, **plain, "text": plain_text or text},
                    )
                return resp.is_success
            resp = await self.client.patch(
                f"https://discord.com/api/v10/channels/{self.chat_id}/messages/{self.message_id}",
                headers={"Authorization": f"Bot {self.token}"},
                json={"content": text, **extra},
            )
            return resp.is_success
        except httpx.HTTPError:
            logger.warning("Live reply edit failed platform=%s", self.platform)
            return False

    # -- lifecycle -----------------------------------------------------------------
    async def start(self) -> None:
        try:
            self.message_id = await self._send(PLACEHOLDER)
            self._shown = PLACEHOLDER
            self._last_edit = time.monotonic()
        except httpx.HTTPError:
            logger.warning("Live reply placeholder failed platform=%s", self.platform)
            self.message_id = None

    def on_tool(self, name: str) -> None:
        self._status = tool_status(name)
        self._draft = ""
        self._schedule()

    def on_turn(self) -> None:
        # Text written before a tool call is thinking aloud, not the answer.
        self._draft = ""

    def on_text(self, delta: str) -> None:
        self._draft += delta
        self._schedule()

    def _schedule(self) -> None:
        if self._closed or self.message_id is None:
            return
        if self._pending is not None and not self._pending.done():
            return
        wait = _MIN_EDIT_SECONDS.get(self.platform, 1.5) - (time.monotonic() - self._last_edit)
        self._pending = asyncio.create_task(self._flush(max(wait, 0.0)))

    async def _flush(self, wait: float) -> None:
        if wait:
            await asyncio.sleep(wait)
        if self._closed:
            return
        text = preview_text(self.platform, self._status, self._draft)
        if text == self._shown:
            return
        self._last_edit = time.monotonic()
        if await self.edit(text):
            self._shown = text

    async def close(self) -> None:
        """Stop previews before the final answer replaces the placeholder."""
        self._closed = True
        if self._pending is not None and not self._pending.done():
            self._pending.cancel()
            try:
                await self._pending
            except (asyncio.CancelledError, Exception):
                pass
