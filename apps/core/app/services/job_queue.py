from datetime import UTC, datetime

from sqlalchemy import func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.config import get_settings
from apps.core.app.models.hr import User
from apps.core.app.models.jobs import Job
from apps.core.app.models.operations import SystemSetting
from apps.core.app.schemas.jobs import (
    GatewayJobCancelResponse,
    GatewayJobCreate,
    GatewayJobCreateResponse,
    GatewayJobStatusResponse,
    JobSummary,
)

MAX_QUEUED_PER_USER = 3


async def enqueue_job(
    session: AsyncSession,
    user: User,
    payload: GatewayJobCreate,
) -> GatewayJobCreateResponse:
    duplicate = await session.scalar(
        select(Job).where(
            Job.platform == payload.platform,
            Job.chat_id == payload.chat_id,
            Job.message_id == payload.message_id,
        )
    )
    if duplicate is not None:
        position = await queue_position(session, duplicate)
        queued_for_user = int(
            await session.scalar(
                select(func.count(Job.id)).where(
                    Job.user_id == user.id,
                    Job.status == "queued",
                )
            )
            or 0
        )
        return GatewayJobCreateResponse(
            id=duplicate.id,
            status=duplicate.status,
            queue_position=position,
            queued_for_user=queued_for_user,
            duplicate=True,
        )

    user_job_counts = (
        await session.execute(
            select(Job.status, func.count(Job.id))
            .where(Job.user_id == user.id, Job.status.in_(["queued", "running"]))
            .group_by(Job.status)
        )
    ).all()
    counts = dict(user_job_counts)
    queued_count = int(counts.get("queued", 0))
    running_count = int(counts.get("running", 0))
    if queued_count >= MAX_QUEUED_PER_USER:
        raise ValueError("queue_limit")
    if running_count > 1:
        raise ValueError("running_limit")

    job = Job(
        user_id=user.id,
        platform=payload.platform,
        chat_id=payload.chat_id,
        message_id=payload.message_id,
        bot=payload.bot,
        request_text=payload.request_text,
        attachments=payload.attachments,
        status="queued",
        priority=0,
        attempts=0,
        cancel_requested=False,
    )
    session.add(job)
    await session.flush()
    position = await queue_position(session, job)
    return GatewayJobCreateResponse(
        id=job.id,
        status="queued",
        queue_position=position,
        queued_for_user=queued_count + 1,
    )


async def queue_position(session: AsyncSession, job: Job) -> int | None:
    if job.status != "queued":
        return None
    ahead = await session.scalar(
        select(func.count(Job.id)).where(
            or_(
                Job.status == "running",
                (Job.status == "queued")
                & or_(
                    Job.priority > job.priority,
                    (
                        (Job.priority == job.priority)
                        & (
                            (Job.enqueued_at < job.enqueued_at)
                            | ((Job.enqueued_at == job.enqueued_at) & (Job.id < job.id))
                        )
                    ),
                ),
            )
        )
    )
    return int(ahead or 0) + 1


async def get_user_job_status(
    session: AsyncSession,
    user: User,
    recent_limit: int,
) -> GatewayJobStatusResponse:
    running = await session.scalar(
        select(Job)
        .where(Job.user_id == user.id, Job.status == "running")
        .order_by(Job.started_at.desc())
        .limit(1)
    )
    queued_jobs = list(
        (
            await session.scalars(
                select(Job)
                .where(Job.user_id == user.id, Job.status == "queued")
                .order_by(Job.priority.desc(), Job.enqueued_at, Job.id)
            )
        ).all()
    )
    recent_jobs = list(
        (
            await session.scalars(
                select(Job)
                .where(Job.user_id == user.id)
                .order_by(Job.enqueued_at.desc(), Job.id.desc())
                .limit(recent_limit)
            )
        ).all()
    )
    return GatewayJobStatusResponse(
        running=_serialize_job(running, None) if running else None,
        queued=[_serialize_job(job, await queue_position(session, job)) for job in queued_jobs],
        recent=[
            _serialize_job(
                job,
                await queue_position(session, job) if job.status == "queued" else None,
            )
            for job in recent_jobs
        ],
    )


async def cancel_user_job(session: AsyncSession, user: User) -> GatewayJobCancelResponse:
    job = await session.scalar(
        select(Job)
        .where(Job.user_id == user.id, Job.status.in_(["running", "queued"]))
        .order_by(
            (Job.status == "running").desc(),
            Job.enqueued_at,
            Job.id,
        )
        .with_for_update()
        .limit(1)
    )
    if job is None:
        return GatewayJobCancelResponse(cancelled=False, status=None)
    if job.status == "queued":
        job.status = "cancelled"
        job.finished_at = datetime.now(UTC)
    else:
        job.cancel_requested = True
    return GatewayJobCancelResponse(
        cancelled=True,
        status=job.status,
        stop_requested=job.status == "running",
    )


async def claim_next_job(session: AsyncSession) -> Job | None:
    # Serialize the global capacity check so concurrent workers cannot oversubscribe.
    await session.execute(text("SELECT pg_advisory_xact_lock(1213350217)"))
    running_count = int(
        await session.scalar(select(func.count(Job.id)).where(Job.status == "running")) or 0
    )
    configured = await session.get(SystemSetting, "max_concurrent_jobs")
    limit = get_settings().max_concurrent_jobs
    if configured and isinstance(configured.value, dict):
        candidate = configured.value.get("value")
        if isinstance(candidate, int) and not isinstance(candidate, bool) and 1 <= candidate <= 20:
            limit = candidate
    if running_count >= limit:
        await session.commit()
        return None

    active_user_job = Job.__table__.alias("active_user_job")
    has_running_job = (
        select(active_user_job.c.id)
        .where(
            active_user_job.c.user_id == Job.user_id,
            active_user_job.c.status == "running",
        )
        .exists()
    )
    job = await session.scalar(
        select(Job)
        .where(Job.status == "queued", ~has_running_job)
        .order_by(Job.priority.desc(), Job.enqueued_at, Job.id)
        .with_for_update(skip_locked=True)
        .limit(1)
    )
    if job is None:
        await session.commit()
        return None

    job.status = "running"
    job.started_at = datetime.now(UTC)
    job.heartbeat_at = job.started_at
    job.attempts += 1
    await session.commit()
    await session.refresh(job)
    return job


def _serialize_job(job: Job, position: int | None) -> JobSummary:
    return JobSummary(
        id=job.id,
        status=job.status,
        bot=job.bot,
        enqueued_at=job.enqueued_at,
        queue_position=position,
    )
