"""How well the assistant is doing: volumes, speed, 👍/👎 and answers people marked wrong.

Numbers come from the job queue, handoffs and chat leave requests that already exist,
so nothing new is collected. Reading the text of answers rated 👎 needs the HR
handoff permission at company scope and is audited, because questions can carry
personal details of the person who asked.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.api.dependencies import get_current_user
from apps.core.app.db import get_db
from apps.core.app.models.assistant import HrHandoff
from apps.core.app.models.email import VerificationItem
from apps.core.app.models.hr import Employee, User
from apps.core.app.models.jobs import Job
from apps.core.app.rbac.authorize import authorize
from apps.core.app.services.audit import append_audit

router = APIRouter(prefix="/assistant", tags=["assistant"])
REVIEW_PERMISSION = "hr.handoff.manage"


async def _can_view(session: AsyncSession, user: User) -> tuple[bool, bool]:
    """(may see the numbers, may read the answers rated 👎)."""
    monitor = await authorize(session, user, "system.monitor", channel="assistant_quality")
    review = await authorize(session, user, REVIEW_PERMISSION, channel="assistant_quality")
    can_review = review.allowed and review.effective_scope == "all"
    return monitor.allowed or review.allowed, can_review


@router.get("/quality")
async def assistant_quality(
    days: int = Query(default=30, ge=1, le=365),
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    allowed, can_review = await _can_view(session, user)
    if not allowed:
        await session.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Bạn không có quyền xem số liệu trợ lý")
    since = datetime.now(UTC) - timedelta(days=days)
    in_window = Job.enqueued_at >= since
    counts = dict(
        (
            await session.execute(
                select(Job.status, func.count()).where(in_window).group_by(Job.status)
            )
        ).all()
    )
    elapsed = func.extract("epoch", Job.finished_at - Job.enqueued_at)
    median, p90 = (
        await session.execute(
            select(
                func.percentile_cont(0.5).within_group(elapsed),
                func.percentile_cont(0.9).within_group(elapsed),
            ).where(in_window, Job.status == "succeeded", Job.finished_at.is_not(None))
        )
    ).one()
    feedback = Job.result["feedback"].astext
    ratings = dict(
        (
            await session.execute(
                select(feedback, func.count())
                .where(in_window, feedback.is_not(None))
                .group_by(feedback)
            )
        ).all()
    )
    handoffs = await session.scalar(
        select(func.count())
        .select_from(HrHandoff)
        .where(HrHandoff.created_at >= since, HrHandoff.confirmed_at.is_not(None))
    )
    chat_leave = await session.scalar(
        select(func.count())
        .select_from(VerificationItem)
        .where(
            VerificationItem.source == "chat",
            VerificationItem.created_at >= since,
            VerificationItem.status != "awaiting_confirmation",
        )
    )
    total = sum(counts.values())
    answered = counts.get("succeeded", 0)
    up, down = ratings.get("up", 0), ratings.get("down", 0)
    await session.commit()
    return {
        "days": days,
        "questions": total,
        "answered": answered,
        "failed": counts.get("failed", 0),
        "cancelled": counts.get("cancelled", 0),
        "median_seconds": round(median, 1) if median is not None else None,
        "p90_seconds": round(p90, 1) if p90 is not None else None,
        "rated_up": up,
        "rated_down": down,
        "satisfaction": round(up / (up + down), 3) if up + down else None,
        "handoffs": handoffs or 0,
        # Share of answered questions that did not need a person: a rough self-service rate.
        "self_service_rate": round(1 - (handoffs or 0) / answered, 3) if answered else None,
        "chat_leave_requests": chat_leave or 0,
        "can_review": can_review,
    }


@router.get("/feedback")
async def rated_down_answers(
    days: int = Query(default=30, ge=1, le=365),
    limit: int = Query(default=20, ge=1, le=100),
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[dict[str, Any]]:
    _allowed, can_review = await _can_view(session, user)
    if not can_review:
        await session.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Bạn không có quyền xem nội dung trả lời")
    since = datetime.now(UTC) - timedelta(days=days)
    rows = (
        await session.execute(
            select(Job, Employee.full_name, Employee.employee_code)
            .join(User, User.id == Job.user_id)
            .outerjoin(Employee, Employee.id == User.employee_id)
            .where(Job.enqueued_at >= since, Job.result["feedback"].astext == "down")
            .order_by(Job.enqueued_at.desc())
            .limit(limit)
        )
    ).all()
    await append_audit(
        session,
        actor_user_id=user.id,
        action="assistant_feedback_reviewed",
        object_type="job",
        metadata={"count": len(rows), "days": days},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return [
        {
            "job_id": str(job.id),
            "asked_at": job.enqueued_at,
            "platform": job.platform,
            "asker": name,
            "employee_code": code,
            "question": job.request_text[:600],
            "answer": str((job.result or {}).get("text", ""))[:1500],
        }
        for job, name, code in rows
    ]
