from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from apps.core.app.api.auth import router as auth_router
from apps.core.app.api.departments import router as departments_router
from apps.core.app.api.documents import router as documents_router
from apps.core.app.api.employees import router as employees_router
from apps.core.app.api.jobs import router as jobs_router
from apps.core.app.api.rbac import router as rbac_router
from apps.core.app.api.telegram import router as telegram_router
from apps.core.app.api.verification import router as verification_router
from apps.core.app.logging import configure_logging

configure_logging()
app = FastAPI(title="HR AI Agent Core API", version="0.1.0")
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

app.include_router(auth_router, prefix="/api/v1")
app.include_router(departments_router, prefix="/api/v1")
app.include_router(documents_router, prefix="/api/v1")
app.include_router(employees_router, prefix="/api/v1")
app.include_router(jobs_router, prefix="/api/v1")
app.include_router(rbac_router, prefix="/api/v1")
app.include_router(telegram_router, prefix="/api/v1")
app.include_router(verification_router, prefix="/api/v1")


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
