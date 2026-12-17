"""Confirm an action the assistant prepared (gateway only, internal token)."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.db import get_db
from apps.core.app.models.hr import User
from apps.core.app.security.internal import internal_token_matches
from apps.core.app.services.agent_actions import ActionError, ActionNotFound, confirm_action

router = APIRouter(prefix="/agent-actions", tags=["agent-actions"])


class ActionConfirmation(BaseModel):
    platform: Literal["telegram", "discord"]
    telegram_user_id: int | None = Field(default=None, gt=0)
    discord_user_id: int | None = Field(default=None, gt=0)
    code: str = Field(pattern=r"^[A-HJ-NP-Z2-9]{8}$")

    @model_validator(mode="after")
    def match_platform_identity(self) -> ActionConfirmation:
        own = self.telegram_user_id if self.platform == "telegram" else self.discord_user_id
        other = self.discord_user_id if self.platform == "telegram" else self.telegram_user_id
        if own is None or other is not None:
            raise ValueError("Confirmation needs exactly the identity of its platform")
        return self


@router.post("/confirm")
async def confirm(
    payload: ActionConfirmation,
    x_internal_token: str | None = Header(default=None),
    session: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    if not internal_token_matches(x_internal_token):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Gateway không được xác thực")
    platform_user_id = (
        payload.telegram_user_id if payload.platform == "telegram" else payload.discord_user_id
    )
    assert platform_user_id is not None
    field = getattr(User, f"{payload.platform}_user_id")
    user = await session.scalar(select(User).where(field == platform_user_id))
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Tài khoản chưa được liên kết")
    try:
        item, message = await confirm_action(
            session, user, payload.platform, platform_user_id, payload.code
        )
    except ActionNotFound as exc:
        await session.rollback()
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không có thao tác phù hợp") from exc
    except ActionError as exc:
        # Expiry or failure is persisted so the code cannot be retried.
        await session.commit()
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    await session.commit()
    return {"id": str(item.id), "kind": item.kind, "message": message}
