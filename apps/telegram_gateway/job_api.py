import os
from typing import Any

import httpx
from dotenv import load_dotenv

load_dotenv()
CORE_API_URL = os.getenv("CORE_API_URL", "http://127.0.0.1:8000/api/v1").rstrip("/")


async def post_job_api(path: str, payload: dict[str, Any]) -> httpx.Response | None:
    token = os.getenv("INTERNAL_TOKEN", "")
    if not token:
        return None
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            return await client.post(
                f"{CORE_API_URL}{path}",
                headers={"X-Internal-Token": token},
                json=payload,
            )
    except httpx.HTTPError:
        return None


def format_job_status(data: dict[str, Any]) -> str:
    lines: list[str] = []
    running = data.get("running")
    if running:
        lines.append(f"Đang xử lý: {str(running['id'])[:8]}.")
    for job in data.get("queued", []):
        position = job.get("queue_position")
        lines.append(f"Đang chờ: {str(job['id'])[:8]}, vị trí {position}.")
    recent = [
        job
        for job in data.get("recent", [])
        if job.get("status") in {"succeeded", "failed", "cancelled"}
    ]
    for job in recent:
        label = {
            "succeeded": "hoàn tất",
            "failed": "thất bại",
            "cancelled": "đã hủy",
        }[job["status"]]
        lines.append(f"Gần đây: {str(job['id'])[:8]} ({label}).")
    if not lines:
        return "Bạn không có yêu cầu đang chờ hoặc đang chạy."
    return "\n".join(lines[:8])


async def post_document_upload(
    platform: str,
    platform_user_id: int,
    filename: str,
    content: bytes,
) -> httpx.Response | None:
    token = os.getenv("INTERNAL_TOKEN", "")
    if not token:
        return None
    payload: dict[str, str | int] = {
        "platform": platform,
        f"{platform}_user_id": platform_user_id,
        "title": filename.rsplit(".", 1)[0][:300] or filename,
        "source_name": filename,
        "access_level": "internal",
    }
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            return await client.post(
                f"{CORE_API_URL}/documents/upload",
                headers={"X-Internal-Token": token},
                data=payload,
                files={"file": (filename, content, "application/octet-stream")},
            )
    except httpx.HTTPError:
        return None


async def confirm_browser_action(
    platform: str, platform_user_id: int, code: str
) -> httpx.Response | None:
    token = os.getenv("DESKTOP_AGENT_TOKEN", "")
    base_url = os.getenv("DESKTOP_AGENT_URL", "http://127.0.0.1:8765").rstrip("/")
    if not token:
        return None
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            return await client.post(
                f"{base_url}/browser/confirm",
                headers={"X-Internal-Token": token},
                json={
                    "platform": platform,
                    "platform_user_id": platform_user_id,
                    "code": code.upper(),
                },
            )
    except httpx.HTTPError:
        return None


async def confirm_latest_browser_action(
    platform: str, platform_user_id: int
) -> httpx.Response | None:
    token = os.getenv("DESKTOP_AGENT_TOKEN", "")
    base_url = os.getenv("DESKTOP_AGENT_URL", "http://127.0.0.1:8765").rstrip("/")
    if not token:
        return None
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            return await client.post(
                f"{base_url}/browser/confirm-latest",
                headers={"X-Internal-Token": token},
                json={"platform": platform, "platform_user_id": platform_user_id},
            )
    except httpx.HTTPError:
        return None
