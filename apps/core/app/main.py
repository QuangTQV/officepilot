import asyncio

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from apps.core.app.api.agent_actions import router as agent_actions_router
from apps.core.app.api.assets import router as assets_router
from apps.core.app.api.assistant_quality import router as assistant_quality_router
from apps.core.app.api.attendance import router as attendance_router
from apps.core.app.api.auth import router as auth_router
from apps.core.app.api.chat_files import router as chat_files_router
from apps.core.app.api.company_events import router as company_events_router
from apps.core.app.api.confirmations import router as confirmations_router
from apps.core.app.api.contracts import router as contracts_router
from apps.core.app.api.departments import router as departments_router
from apps.core.app.api.desktop import router as desktop_router
from apps.core.app.api.discord_fast import router as discord_fast_router
from apps.core.app.api.documents import router as documents_router
from apps.core.app.api.documents_gen import router as documents_gen_router
from apps.core.app.api.email_replies import router as email_replies_router
from apps.core.app.api.employees import router as employees_router
from apps.core.app.api.hr_handoffs import router as hr_handoffs_router
from apps.core.app.api.hr_records import router as hr_records_router
from apps.core.app.api.imports import router as imports_router
from apps.core.app.api.jobs import router as jobs_router
from apps.core.app.api.leave_submissions import router as leave_submissions_router
from apps.core.app.api.llm_config import router as llm_config_router
from apps.core.app.api.mcp import router as mcp_router
from apps.core.app.api.operations import router as operations_router
from apps.core.app.api.rbac import router as rbac_router
from apps.core.app.api.recurring_tasks import router as recurring_tasks_router
from apps.core.app.api.structured_data import router as structured_data_router
from apps.core.app.api.telegram import router as telegram_router
from apps.core.app.api.tool_config import router as tool_config_router
from apps.core.app.api.verification import router as verification_router
from apps.core.app.api.wiki import router as wiki_router
from apps.core.app.logging import configure_logging

configure_logging()
app = FastAPI(title="HR AI Agent Core API", version="0.1.0")
_operations_monitor_task: asyncio.Task[None] | None = None


@app.on_event("startup")
async def start_operations_monitor() -> None:
    global _operations_monitor_task
    from apps.workers.ops_monitor import monitor_stale_components

    _operations_monitor_task = asyncio.create_task(monitor_stale_components())


@app.on_event("shutdown")
async def stop_operations_monitor() -> None:
    if _operations_monitor_task is not None:
        _operations_monitor_task.cancel()


app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:5173",
        "http://localhost:5173",
        "http://127.0.0.1:4173",
        "http://localhost:4173",
    ],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Content-Type", "X-CSRF-Token"],
)

app.include_router(assets_router, prefix="/api/v1")
app.include_router(assistant_quality_router, prefix="/api/v1")
app.include_router(agent_actions_router, prefix="/api/v1")
app.include_router(attendance_router, prefix="/api/v1")
app.include_router(auth_router, prefix="/api/v1")
app.include_router(chat_files_router, prefix="/api/v1")
app.include_router(contracts_router, prefix="/api/v1")
app.include_router(departments_router, prefix="/api/v1")
app.include_router(desktop_router, prefix="/api/v1")
app.include_router(discord_fast_router, prefix="/api/v1")
app.include_router(documents_router, prefix="/api/v1")
app.include_router(documents_gen_router, prefix="/api/v1")
app.include_router(structured_data_router, prefix="/api/v1")
app.include_router(employees_router, prefix="/api/v1")
app.include_router(hr_handoffs_router, prefix="/api/v1")
app.include_router(hr_records_router, prefix="/api/v1")
app.include_router(imports_router, prefix="/api/v1")
app.include_router(llm_config_router, prefix="/api/v1")
app.include_router(jobs_router, prefix="/api/v1")
app.include_router(leave_submissions_router, prefix="/api/v1")
app.include_router(mcp_router, prefix="/api/v1")
app.include_router(operations_router, prefix="/api/v1")
app.include_router(rbac_router, prefix="/api/v1")
app.include_router(recurring_tasks_router, prefix="/api/v1")
app.include_router(company_events_router, prefix="/api/v1")
app.include_router(telegram_router, prefix="/api/v1")
app.include_router(confirmations_router, prefix="/api/v1")
app.include_router(email_replies_router, prefix="/api/v1")
app.include_router(tool_config_router, prefix="/api/v1")
app.include_router(verification_router, prefix="/api/v1")
app.include_router(wiki_router, prefix="/api/v1")


@app.get("/health", tags=["health"])
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/ready", tags=["health"])
async def ready() -> JSONResponse:
    from apps.core.app.db import engine

    try:
        async with engine.connect() as connection:
            await connection.exec_driver_sql("SELECT 1")
    except Exception:
        return JSONResponse({"status": "not_ready", "database": "unavailable"}, status_code=503)
    return JSONResponse({"status": "ready", "database": "ok"})
