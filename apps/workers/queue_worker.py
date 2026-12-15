"""PostgreSQL queue worker with permission-checked read-only HR tools."""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import select

from apps.agent_runtime.hr_tools import available_tools, execute_hr_tool, validate_tool_arguments
from apps.agent_runtime.loop import SYSTEM_PROMPT, AgentConfig, SessionStore, run_agent_turn
from apps.core.app.config import get_settings
from apps.core.app.db import SessionLocal
from apps.core.app.models.hr import User
from apps.core.app.models.jobs import Job
from apps.core.app.services.audit import append_audit
from apps.core.app.services.job_queue import claim_next_job
from apps.workers.heartbeats import heartbeat_loop
from packages.llm_gateway import LLMGateway

logger = logging.getLogger("officepilot.worker")
MAX_JOB_SECONDS = 600
POLL_SECONDS = 1
SESSIONS = SessionStore()


def _resolve_notifier_token(platform: str, bot: str) -> str:
    if platform == "discord":
        unified = os.getenv("DISCORD_BOT_TOKEN", "").strip()
        if unified:
            return unified
    token_name = {
        ("telegram", "employee"): "TELEGRAM_EMP_BOT_TOKEN",
        ("telegram", "executive"): "TELEGRAM_EXEC_BOT_TOKEN",
        ("discord", "employee"): "DISCORD_EMP_BOT_TOKEN",
        ("discord", "executive"): "DISCORD_EXEC_BOT_TOKEN",
    }[(platform, bot)]
    return os.getenv(token_name, "").strip()


async def _notify(job: Job, text: str) -> None:
    token = _resolve_notifier_token(job.platform, job.bot)
    if not token:
        logger.error("No notifier token configured for platform=%s bot=%s", job.platform, job.bot)
        return
    async with httpx.AsyncClient(timeout=15) as client:
        if job.platform == "telegram":
            resp = await client.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                json={
                    "chat_id": job.chat_id,
                    "text": text[:4000],
                    "reply_to_message_id": job.message_id,
                },
            )
        else:
            resp = await client.post(
                f"https://discord.com/api/v10/channels/{job.chat_id}/messages",
                headers={"Authorization": f"Bot {token}"},
                json={
                    "content": text[:1900],
                    "message_reference": {
                        "message_id": str(job.message_id),
                        "fail_if_not_exists": False,
                    },
                },
            )
        if not resp.is_success:
            logger.warning(
                "Notifier delivery failed platform=%s status=%s", job.platform, resp.status_code
            )


async def _process(job_id: Any, llm: LLMGateway) -> None:
    async with SessionLocal() as session:
        job = await session.get(Job, job_id)
        if job is None or job.status != "running":
            return
        request_text = job.request_text
        job_uuid = job.id
        user_id = job.user_id
        job_platform = job.platform
        session_key = (job_platform, str(job.chat_id), str(job.user_id))
    response_text = ""
    failed = False
    cancelled = False
    try:
        async with asyncio.timeout(MAX_JOB_SECONDS):
            async with SessionLocal() as init_session:
                user = await init_session.get(User, user_id)
                if user is None:
                    raise RuntimeError("Job owner no longer exists")
                authorized_tools = await available_tools(init_session, user)

            async def _validate(tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
                async with SessionLocal() as val_session:
                    return await validate_tool_arguments(tool_name, args, val_session)

            async def _execute(tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
                # Separate session per call so parallel tool tasks never share one AsyncSession.
                async with SessionLocal() as call_session:
                    call_user = await call_session.get(User, user_id)
                    if call_user is None:
                        raise RuntimeError("Job owner no longer exists")
                    await append_audit(
                        call_session,
                        actor_user_id=call_user.id,
                        action="agent_tool_call",
                        object_type="job_tool",
                        object_id=str(job_uuid),
                        metadata={"tool": tool_name},
                        ip_or_channel="agent_runtime",
                    )
                    result = await execute_hr_tool(
                        call_session,
                        call_user,
                        tool_name,
                        args,
                        platform=job_platform,
                        platform_user_id=getattr(call_user, f"{job_platform}_user_id", None),
                    )
                    await call_session.commit()
                    return result

            async def _is_cancelled() -> bool:
                async with SessionLocal() as check_session:
                    current = await check_session.get(Job, job_uuid)
                    return bool(current is not None and current.cancel_requested)

            agent_result = await run_agent_turn(
                llm,
                authorized_tools,
                request_text[:8000],
                _execute,
                _validate,
                history=SESSIONS.get(session_key),
                system_prompt=SYSTEM_PROMPT,
                config=AgentConfig(turn_timeout_s=get_settings().llm_timeout_s),
                is_cancelled=_is_cancelled,
                job_id=str(job_uuid),
            )
            if agent_result.stopped_reason == "cancelled":
                cancelled = True
                response_text = "Yêu cầu đã được dừng."
            else:
                SESSIONS.save(session_key, agent_result.messages)
                if agent_result.stopped_reason == "max_turns" and not agent_result.text:
                    response_text = (
                        "Đã đạt giới hạn bước xử lý. Vui lòng hỏi lại với yêu cầu cụ thể hơn."
                    )
                elif agent_result.stopped_reason == "timeout" and not agent_result.text:
                    response_text = "Quá thời gian xử lý yêu cầu. Vui lòng thử lại sau."
                else:
                    response_text = (
                        agent_result.text or "Xin lỗi, hệ thống chưa tạo được câu trả lời."
                    )
    except Exception:
        failed = True
        logger.exception("Job failed: %s", job_uuid)
        response_text = f"Hệ thống đang bận, vui lòng thử lại sau. Mã yêu cầu: {str(job_uuid)[:8]}"

    async with SessionLocal() as session:
        job = await session.get(Job, job_uuid)
        if job is None:
            return
        if cancelled or job.cancel_requested:
            job.status = "cancelled"
            response_text = "Yêu cầu đã được dừng."
        else:
            job.status = "failed" if failed else "succeeded"
        job.result = {"text": response_text[:8000]}
        job.error = "provider_error" if failed else None
        job.finished_at = datetime.now(UTC)
        await session.commit()
        delivery_job = job
    try:
        await _notify(delivery_job, response_text)
    except Exception:
        logger.exception("Could not deliver result for job %s", job_uuid)


async def _worker_loop(llm: LLMGateway) -> None:
    while True:
        async with SessionLocal() as session:
            job = await claim_next_job(session)
        if job is None:
            await asyncio.sleep(POLL_SECONDS)
            continue
        try:
            await _process(job.id, llm)
        except Exception:
            logger.exception("Unhandled error processing job %s", job.id)


async def recover_stale_jobs() -> None:
    cutoff = datetime.now(UTC) - timedelta(seconds=MAX_JOB_SECONDS)
    async with SessionLocal() as session:
        stale = list(
            (
                await session.scalars(
                    select(Job)
                    .where(Job.status == "running", Job.started_at < cutoff)
                    .with_for_update(skip_locked=True)
                )
            ).all()
        )
        for job in stale:
            if job.attempts < 3:
                job.status = "queued"
                job.started_at = None
                job.cancel_requested = False
            else:
                job.status = "failed"
                job.error = "worker_timeout"
                job.finished_at = datetime.now(UTC)
        await session.commit()


async def run() -> None:
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    settings = get_settings()
    llm = LLMGateway(
        settings.llm_config_file, sensitive_data_local_only=settings.sensitive_data_local_only
    )
    await recover_stale_jobs()
    logger.info("Queue worker started")
    await asyncio.gather(
        *(_worker_loop(llm) for _ in range(settings.max_concurrent_jobs)),
        heartbeat_loop("queue_worker"),
    )


if __name__ == "__main__":
    asyncio.run(run())
