from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.db import get_db
from apps.core.app.models.hr import Employee, User
from apps.core.app.models.jobs import Job
from apps.core.app.rbac.authorize import authorize
from apps.core.app.schemas.jobs import (
    GatewayJobCancelRequest,
    GatewayJobCancelResponse,
    GatewayJobCreate,
    GatewayJobCreateResponse,
    GatewayJobFeedbackRequest,
    GatewayJobFeedbackResponse,
    GatewayJobStatusRequest,
    GatewayJobStatusResponse,
)
from apps.core.app.security.internal import internal_token_matches
from apps.core.app.services.audit import append_audit
from apps.core.app.services.job_queue import cancel_user_job, enqueue_job, get_user_job_status

router = APIRouter(prefix="/jobs", tags=["jobs"])


async def _authorized_gateway_user(
    session: AsyncSession,
    payload: GatewayJobCreate
    | GatewayJobStatusRequest
    | GatewayJobCancelRequest
    | GatewayJobFeedbackRequest,
    *,
    lock_user: bool = False,
) -> User:
    platform_user_id = payload.platform_user_id
    if platform_user_id is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Thiếu định danh nền tảng")
    identity_field = f"{payload.platform}_user_id"
    statement = select(User).where(getattr(User, identity_field) == platform_user_id)
    if lock_user:
        statement = statement.with_for_update()
    user = await session.scalar(statement)
    if user is None:
        await append_audit(
            session,
            action="unlinked_job_attempt",
            object_type=f"{payload.platform}_identity",
            metadata={"bot": payload.bot, "platform": payload.platform},
            ip_or_channel=f"{payload.platform}_gateway",
        )
        await session.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Tài khoản chưa được liên kết")

    if payload.bot == "employee" and user.employee_id is None:
        await append_audit(
            session,
            actor_user_id=user.id,
            action="job_enqueue_denied",
            object_type="user",
            object_id=str(user.id),
            metadata={"reason": "employee_account_required", "platform": payload.platform},
            ip_or_channel=f"{payload.platform}_gateway",
        )
        await session.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Bạn chưa được cấp quyền sử dụng bot này")

    permission = await authorize(
        session,
        user,
        f"chat.{payload.bot}_bot.use",
        channel=f"{payload.platform}_gateway",
    )
    if not permission.allowed:
        await session.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Bạn chưa được cấp quyền sử dụng bot này")

    if user.employee_id is not None:
        employee_status = await session.scalar(
            select(Employee.status).where(Employee.id == user.employee_id)
        )
        if employee_status == "terminated":
            await session.commit()
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Tài khoản nhân viên không hoạt động")
    return user


def _require_internal_token(token: str | None) -> None:
    if not internal_token_matches(token):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Không xác thực được Gateway")


@router.post("", response_model=GatewayJobCreateResponse, status_code=status.HTTP_202_ACCEPTED)
async def submit_job(
    payload: GatewayJobCreate,
    internal_token: str | None = Header(default=None, alias="X-Internal-Token"),
    session: AsyncSession = Depends(get_db),
) -> GatewayJobCreateResponse:
    _require_internal_token(internal_token)
    user = await _authorized_gateway_user(session, payload, lock_user=True)
    try:
        result = await enqueue_job(session, user, payload)
    except ValueError as exc:
        await append_audit(
            session,
            actor_user_id=user.id,
            action="job_enqueue_rejected",
            object_type="job_queue",
            metadata={"reason": str(exc), "platform": payload.platform},
            ip_or_channel=f"{payload.platform}_gateway",
        )
        await session.commit()
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Bạn đang có quá nhiều yêu cầu chờ xử lý. Vui lòng thử lại sau.",
        ) from exc

    if not result.duplicate:
        await append_audit(
            session,
            actor_user_id=user.id,
            action="job_enqueued",
            object_type="job",
            object_id=str(result.id),
            metadata={"platform": payload.platform, "bot": payload.bot},
            ip_or_channel=f"{payload.platform}_gateway",
        )
    await session.commit()
    return result


@router.post("/status", response_model=GatewayJobStatusResponse)
async def get_job_status(
    payload: GatewayJobStatusRequest,
    internal_token: str | None = Header(default=None, alias="X-Internal-Token"),
    session: AsyncSession = Depends(get_db),
) -> GatewayJobStatusResponse:
    _require_internal_token(internal_token)
    user = await _authorized_gateway_user(session, payload)
    result = await get_user_job_status(session, user, payload.recent_limit)
    await append_audit(
        session,
        actor_user_id=user.id,
        action="job_status_read",
        object_type="job_queue",
        metadata={"platform": payload.platform},
        ip_or_channel=f"{payload.platform}_gateway",
    )
    await session.commit()
    return result


@router.post("/cancel", response_model=GatewayJobCancelResponse)
async def cancel_job(
    payload: GatewayJobCancelRequest,
    internal_token: str | None = Header(default=None, alias="X-Internal-Token"),
    session: AsyncSession = Depends(get_db),
) -> GatewayJobCancelResponse:
    _require_internal_token(internal_token)
    user = await _authorized_gateway_user(session, payload)
    result = await cancel_user_job(session, user)
    if result.cancelled:
        await append_audit(
            session,
            actor_user_id=user.id,
            action="job_cancel_requested" if result.stop_requested else "job_cancelled",
            object_type="job_queue",
            metadata={"status": result.status, "platform": payload.platform},
            ip_or_channel=f"{payload.platform}_gateway",
        )
    await session.commit()
    return result


@router.post("/feedback", response_model=GatewayJobFeedbackResponse)
async def record_feedback(
    payload: GatewayJobFeedbackRequest,
    internal_token: str | None = Header(default=None, alias="X-Internal-Token"),
    session: AsyncSession = Depends(get_db),
) -> GatewayJobFeedbackResponse:
    """👍/👎 under an answer. Only the person who asked can rate it; the last tap counts."""
    _require_internal_token(internal_token)
    user = await _authorized_gateway_user(session, payload)
    job = await session.get(Job, payload.job_id, with_for_update=True)
    if (
        job is None
        or job.user_id != user.id
        or job.platform != payload.platform
        or job.status != "succeeded"
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy câu trả lời")
    job.result = {**(job.result or {}), "feedback": payload.rating}
    await append_audit(
        session,
        actor_user_id=user.id,
        action="answer_feedback",
        object_type="job",
        object_id=str(job.id),
        metadata={"rating": payload.rating, "platform": payload.platform},
        ip_or_channel=f"{payload.platform}_gateway",
    )
    await session.commit()
    return GatewayJobFeedbackResponse(recorded=True)
