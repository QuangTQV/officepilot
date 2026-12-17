from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.db import get_db
from apps.core.app.models.hr import User
from apps.core.app.security.internal import internal_token_matches
from apps.core.app.services.leave_submissions import (
    LeaveSubmissionError,
    SubmissionNotFound,
    confirm_leave_submission,
    submission_summary,
)

router = APIRouter(prefix="/leave-submissions", tags=["leave-submissions"])


class LeaveSubmissionConfirmation(BaseModel):
    platform: Literal["telegram", "discord"]
    telegram_user_id: int | None = Field(default=None, gt=0)
    discord_user_id: int | None = Field(default=None, gt=0)
    code: str = Field(pattern=r"^[A-HJ-NP-Z2-9]{8}$")

    @model_validator(mode="after")
    def match_platform_identity(self) -> LeaveSubmissionConfirmation:
        own = self.telegram_user_id if self.platform == "telegram" else self.discord_user_id
        other = self.discord_user_id if self.platform == "telegram" else self.telegram_user_id
        if own is None or other is not None:
            raise ValueError("Confirmation needs exactly the identity of its platform")
        return self


@router.post("/confirm")
async def confirm_submission(
    payload: LeaveSubmissionConfirmation,
    x_internal_token: str | None = Header(default=None),
    session: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    if not internal_token_matches(x_internal_token):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Gateway không được xác thực")
    platform_user_id = (
        payload.telegram_user_id if payload.platform == "telegram" else payload.discord_user_id
    )
    field = getattr(User, f"{payload.platform}_user_id")
    user = await session.scalar(select(User).where(field == platform_user_id))
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Tài khoản chưa được liên kết")
    try:
        item = await confirm_leave_submission(
            session, user, payload.platform, platform_user_id, payload.code
        )
    except SubmissionNotFound as exc:
        await session.rollback()
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không có yêu cầu nghỉ phù hợp") from exc
    except LeaveSubmissionError as exc:
        # Expiry or invalidation is persisted so the code cannot be retried.
        await session.commit()
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    await session.commit()
    return {"id": str(item.id), "status": item.status, **submission_summary(item)}
