"""Cancel a pending chat confirmation (MCP, leave, attendance, handoff, action, browser).

Used by the "Hủy" button under a confirmation message. Only the owner of the code can
cancel it, and only while it is still waiting for confirmation.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.db import get_db
from apps.core.app.models.actions import AgentAction
from apps.core.app.models.assistant import HrHandoff
from apps.core.app.models.email import VerificationItem
from apps.core.app.models.hr import AttendanceException, User
from apps.core.app.models.operations import BrowserActionConfirmation, MCPToolConfirmation
from apps.core.app.security.internal import internal_token_matches
from apps.core.app.services import (
    agent_actions,
    attendance,
    browser_confirmations,
    hr_handoffs,
    leave_submissions,
)
from apps.core.app.services.audit import append_audit
from apps.core.app.services.mcp_confirmations import confirmation_code_hash

router = APIRouter(prefix="/confirmations", tags=["confirmations"])


class CancelRequest(BaseModel):
    platform: Literal["telegram", "discord"]
    telegram_user_id: int | None = Field(default=None, gt=0)
    discord_user_id: int | None = Field(default=None, gt=0)
    code: str = Field(pattern=r"^[A-Za-z0-9]{8}$")

    @model_validator(mode="after")
    def one_identity(self):
        own = self.telegram_user_id if self.platform == "telegram" else self.discord_user_id
        other = self.discord_user_id if self.platform == "telegram" else self.telegram_user_id
        if own is None or other is not None:
            raise ValueError("exactly the platform's user id is required")
        return self

    @property
    def platform_user_id(self) -> int:
        value = self.telegram_user_id if self.platform == "telegram" else self.discord_user_id
        assert value is not None
        return value


async def _find(session: AsyncSession, user: User, payload: CancelRequest):
    """Return (kind, row) for the caller's pending item with this code, if any."""
    code = payload.code.upper()
    platform, platform_user_id = payload.platform, payload.platform_user_id
    row = await session.scalar(
        select(BrowserActionConfirmation)
        .where(
            BrowserActionConfirmation.code_hash == browser_confirmations.code_hash(code),
            BrowserActionConfirmation.user_id == user.id,
            BrowserActionConfirmation.platform == platform,
            BrowserActionConfirmation.platform_user_id == platform_user_id,
        )
        .with_for_update()
    )
    if row is not None:
        return "browser", row, row.status == "pending"
    row = await session.scalar(
        select(MCPToolConfirmation)
        .where(
            MCPToolConfirmation.code_hash == confirmation_code_hash(code),
            MCPToolConfirmation.user_id == user.id,
            MCPToolConfirmation.platform == platform,
            MCPToolConfirmation.platform_user_id == platform_user_id,
        )
        .with_for_update()
    )
    if row is not None:
        return "mcp", row, row.status == "pending"
    row = await session.scalar(
        select(HrHandoff)
        .where(
            HrHandoff.confirmation_code_hash == hr_handoffs.code_hash(code),
            HrHandoff.requester_user_id == user.id,
            HrHandoff.platform == platform,
            HrHandoff.platform_user_id == platform_user_id,
        )
        .with_for_update()
    )
    if row is not None:
        return "handoff", row, row.status == "awaiting_confirmation"
    row = await session.scalar(
        select(VerificationItem)
        .where(
            VerificationItem.confirmation_code_hash == leave_submissions.code_hash(code),
            VerificationItem.requester_user_id == user.id,
            VerificationItem.source == "chat",
        )
        .with_for_update()
    )
    if row is not None:
        return "leave", row, row.status == "awaiting_confirmation"
    row = await session.scalar(
        select(AttendanceException)
        .where(
            AttendanceException.confirmation_code_hash == attendance.code_hash(code),
            AttendanceException.created_by == user.id,
            AttendanceException.platform == platform,
            AttendanceException.platform_user_id == platform_user_id,
        )
        .with_for_update()
    )
    if row is not None:
        return "attendance", row, row.status == "awaiting_confirmation"
    row = await session.scalar(
        select(AgentAction)
        .where(
            AgentAction.code_hash == agent_actions.code_hash(code),
            AgentAction.user_id == user.id,
            AgentAction.platform == platform,
            AgentAction.platform_user_id == platform_user_id,
        )
        .with_for_update()
    )
    if row is not None:
        return "action", row, row.status == "awaiting_confirmation"
    return None, None, False


@router.post("/cancel")
async def cancel_confirmation(
    payload: CancelRequest,
    token: str | None = Header(default=None, alias="X-Internal-Token"),
    session: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    if not internal_token_matches(token):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Không xác thực được Gateway")
    field = f"{payload.platform}_user_id"
    user = await session.scalar(
        select(User).where(getattr(User, field) == payload.platform_user_id)
    )
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Tài khoản chưa được liên kết")
    try:
        kind, row, pending = await _find(session, user, payload)
    except ValueError as exc:  # confirmation keys are not configured
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Chưa cấu hình khóa xác nhận"
        ) from exc
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không có thao tác nào với mã này")
    if not pending:
        raise HTTPException(status.HTTP_409_CONFLICT, "Thao tác này đã được xử lý")
    row.status = "cancelled"
    if kind == "action":
        row.code_hash = None
    if kind == "browser":
        row.finished_at = datetime.now(UTC)
    await append_audit(
        session,
        actor_user_id=user.id,
        action="chat_confirmation_cancelled",
        object_type=f"{kind}_confirmation",
        object_id=str(row.id),
        metadata={"kind": kind},
        ip_or_channel=f"{payload.platform}_gateway",
    )
    await session.commit()
    return {"status": "cancelled", "kind": kind}
