import hashlib
import hmac
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.config import get_settings
from apps.core.app.db import get_db
from apps.core.app.models.hr import Employee, TelegramLinkCode, User
from apps.core.app.rbac.authorize import authorize
from apps.core.app.schemas.telegram import (
    DiscordLinkRequest,
    TelegramIdentityRequest,
    TelegramIdentityResponse,
    TelegramLinkRequest,
    TelegramLinkResponse,
)
from apps.core.app.security.internal import internal_token_matches
from apps.core.app.services.audit import append_audit

router = APIRouter(prefix="/telegram", tags=["telegram"])


def _code_hash(code: str) -> str:
    key = get_settings().app_secret_key.get_secret_value()
    if len(key.encode("utf-8")) < 32:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "APP_SECRET_KEY cần tối thiểu 32 byte để xác thực mã liên kết",
        )
    return hmac.new(key.encode(), code.encode(), hashlib.sha256).hexdigest()


@router.post("/identity", response_model=TelegramIdentityResponse)
async def authorize_telegram_identity(
    payload: TelegramIdentityRequest,
    internal_token: str | None = Header(default=None, alias="X-Internal-Token"),
    session: AsyncSession = Depends(get_db),
) -> TelegramIdentityResponse:
    if not internal_token_matches(internal_token):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Không xác thực được Gateway")

    identity_field = f"{payload.platform}_user_id"
    platform_user_id = getattr(payload, identity_field)
    user = await session.scalar(
        select(User).where(getattr(User, identity_field) == platform_user_id)
    )
    if user is None:
        await append_audit(
            session,
            action="unlinked_access_attempt",
            object_type=f"{payload.platform}_identity",
            metadata={"bot": payload.bot, "platform": payload.platform},
            ip_or_channel=f"{payload.platform}_gateway",
        )
        await session.commit()
        return TelegramIdentityResponse(authorized=False, reason="unlinked")

    if not user.is_active:
        await append_audit(
            session,
            actor_user_id=user.id,
            action=f"{payload.platform}_access_denied",
            object_type="user",
            object_id=str(user.id),
            metadata={"bot": payload.bot, "platform": payload.platform, "reason": "user_inactive"},
            ip_or_channel=f"{payload.platform}_gateway",
        )
        await session.commit()
        return TelegramIdentityResponse(authorized=False, reason="inactive")

    if user.employee_id is not None:
        employee_status = await session.scalar(
            select(Employee.status).where(Employee.id == user.employee_id)
        )
        if employee_status == "terminated":
            await append_audit(
                session,
                actor_user_id=user.id,
                action=f"{payload.platform}_access_denied",
                object_type="user",
                object_id=str(user.id),
                metadata={
                    "bot": payload.bot,
                    "platform": payload.platform,
                    "reason": "employee_terminated",
                },
                ip_or_channel=f"{payload.platform}_gateway",
            )
            await session.commit()
            return TelegramIdentityResponse(authorized=False, reason="inactive")

    if payload.bot == "employee" and user.employee_id is None:
        await append_audit(
            session,
            actor_user_id=user.id,
            action=f"{payload.platform}_access_denied",
            object_type="user",
            object_id=str(user.id),
            metadata={
                "bot": payload.bot,
                "platform": payload.platform,
                "reason": "employee_account_required",
            },
            ip_or_channel=f"{payload.platform}_gateway",
        )
        await session.commit()
        return TelegramIdentityResponse(authorized=False, reason="wrong_bot")

    permission_code = f"chat.{payload.bot}_bot.use"
    decision = await authorize(
        session, user, permission_code, channel=f"{payload.platform}_gateway"
    )
    await session.commit()
    if not decision.allowed:
        return TelegramIdentityResponse(authorized=False, reason="wrong_bot")
    return TelegramIdentityResponse(authorized=True, reason="authorized")


@router.post("/link", response_model=TelegramLinkResponse)
async def link_telegram_identity(
    payload: TelegramLinkRequest,
    internal_token: str | None = Header(default=None, alias="X-Internal-Token"),
    session: AsyncSession = Depends(get_db),
) -> TelegramLinkResponse:
    if not internal_token_matches(internal_token):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Không xác thực được Telegram Gateway")

    return await _link_external_identity(
        session,
        code=payload.code,
        platform="telegram",
        platform_user_id=payload.telegram_user_id,
    )


@router.post("/discord/link", response_model=TelegramLinkResponse)
async def link_discord_identity(
    payload: DiscordLinkRequest,
    internal_token: str | None = Header(default=None, alias="X-Internal-Token"),
    session: AsyncSession = Depends(get_db),
) -> TelegramLinkResponse:
    if not internal_token_matches(internal_token):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Không xác thực được Discord Gateway")

    return await _link_external_identity(
        session,
        code=payload.code,
        platform="discord",
        platform_user_id=payload.discord_user_id,
    )


async def _link_external_identity(
    session: AsyncSession,
    *,
    code: str,
    platform: str,
    platform_user_id: int,
) -> TelegramLinkResponse:
    now = datetime.now(UTC)
    link_code = await session.scalar(
        select(TelegramLinkCode)
        .where(
            TelegramLinkCode.code_hash == _code_hash(code),
            TelegramLinkCode.platform == platform,
            TelegramLinkCode.used_at.is_(None),
            TelegramLinkCode.expires_at > now,
        )
        .with_for_update()
    )
    if link_code is None:
        await append_audit(
            session,
            action=f"{platform}_link_rejected",
            object_type=f"{platform}_link_code",
            metadata={"platform": platform, "reason": "invalid_or_expired_code"},
            ip_or_channel=f"{platform}_gateway",
        )
        await session.commit()
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "Mã liên kết không hợp lệ hoặc đã hết hạn"
        )

    employee = await session.get(Employee, link_code.employee_id)
    target_user = await session.scalar(
        select(User).where(User.employee_id == link_code.employee_id)
    )
    if (
        employee is None
        or employee.status == "terminated"
        or target_user is None
        or not target_user.is_active
    ):
        await append_audit(
            session,
            action=f"{platform}_link_rejected",
            object_type="employee",
            object_id=str(link_code.employee_id),
            metadata={"platform": platform, "reason": "account_unavailable"},
            ip_or_channel=f"{platform}_gateway",
        )
        await session.commit()
        raise HTTPException(status.HTTP_409_CONFLICT, "Tài khoản nhân viên không thể liên kết")

    identity_field = f"{platform}_user_id"
    existing_user = await session.scalar(
        select(User).where(getattr(User, identity_field) == platform_user_id)
    )
    if existing_user is not None and existing_user.id != target_user.id:
        await append_audit(
            session,
            action=f"{platform}_link_rejected",
            object_type="employee",
            object_id=str(employee.id),
            metadata={"platform": platform, "reason": "identity_already_linked"},
            ip_or_channel=f"{platform}_gateway",
        )
        await session.commit()
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Tài khoản {platform.title()} đã liên kết với hồ sơ khác",
        )

    if getattr(target_user, identity_field) not in {None, platform_user_id}:
        await append_audit(
            session,
            action=f"{platform}_link_rejected",
            object_type="employee",
            object_id=str(employee.id),
            metadata={"platform": platform, "reason": "employee_has_other_identity"},
            ip_or_channel=f"{platform}_gateway",
        )
        await session.commit()
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Hồ sơ đã liên kết {platform.title()} khác; yêu cầu quản trị viên gỡ liên kết trước",
        )

    setattr(target_user, identity_field, platform_user_id)
    link_code.used_at = now
    await append_audit(
        session,
        actor_user_id=target_user.id,
        action=f"{platform}_linked",
        object_type="employee",
        object_id=str(employee.id),
        metadata={"platform": platform, "linked": True},
        ip_or_channel=f"{platform}_gateway",
    )
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Tài khoản {platform.title()} vừa được liên kết với hồ sơ khác",
        ) from exc
    return TelegramLinkResponse(linked=True, message=f"Liên kết {platform.title()} thành công")
