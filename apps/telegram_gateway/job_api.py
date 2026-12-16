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
    return await post_job_api(
        "/desktop/browser/confirm",
        {"platform": platform, f"{platform}_user_id": platform_user_id, "code": code.upper()},
    )


async def confirm_latest_browser_action(
    platform: str, platform_user_id: int
) -> httpx.Response | None:
    return await post_job_api(
        "/desktop/browser/confirm-latest",
        {"platform": platform, f"{platform}_user_id": platform_user_id},
    )


async def confirm_mcp_tool(
    platform: str, platform_user_id: int, code: str
) -> httpx.Response | None:
    return await post_job_api(
        "/mcp/confirm",
        {"platform": platform, f"{platform}_user_id": platform_user_id, "code": code.upper()},
    )


async def confirm_leave_submission(
    platform: str, platform_user_id: int, code: str
) -> httpx.Response | None:
    return await post_job_api(
        "/leave-submissions/confirm",
        {"platform": platform, f"{platform}_user_id": platform_user_id, "code": code.upper()},
    )


async def confirm_hr_handoff(
    platform: str, platform_user_id: int, code: str
) -> httpx.Response | None:
    return await post_job_api(
        "/hr-handoffs/confirm",
        {"platform": platform, f"{platform}_user_id": platform_user_id, "code": code.upper()},
    )


def format_handoff_confirmation(response: httpx.Response) -> str:
    if response.is_success:
        label = response.json().get("category_label", "")
        return (
            f"Đã chuyển yêu cầu ({label}) cho HR kèm nội dung cuộc trò chuyện. "
            "HR sẽ trả lời bạn qua chat."
        )
    try:
        detail = response.json().get("detail")
    except ValueError:
        detail = None
    if response.status_code == 409 and isinstance(detail, str):
        return detail
    return "Chưa chuyển được yêu cầu cho HR. Vui lòng thử lại sau."


def format_browser_confirmation(response: httpx.Response | None) -> str:
    if response is None:
        return "Chưa kết nối được hệ thống. Vui lòng thử lại sau."
    if response.is_success:
        data = response.json()
        title = str(data.get("title") or "website")[:120]
        if data.get("submitted"):
            return f"Đã thực hiện thao tác đã xác nhận trên trang “{title}”."
        return (
            f"Đã điền sẵn trên trang “{title}” và để tab mở trong Chrome; "
            "hãy tự kiểm tra rồi gửi biểu mẫu."
        )
    messages = {
        404: "Không có thao tác web nào chờ xác nhận với mã này.",
        409: "Thao tác web này đã được xử lý hoặc không còn hợp lệ.",
        410: "Mã xác nhận đã hết hạn; hãy yêu cầu lại.",
        403: "Website hoặc hành động không còn được phép (không điền ô mật khẩu).",
    }
    return messages.get(
        response.status_code, "Chrome chưa thực hiện được thao tác. Vui lòng thử lại sau."
    )


def format_leave_confirmation(response: httpx.Response) -> str:
    if response.is_success:
        data = response.json()
        return (
            f"Đã gửi HR yêu cầu nghỉ {data.get('period', '')} "
            f"({data.get('days', '?')} ngày làm việc). "
            "HR sẽ xác minh và duyệt; bạn sẽ nhận thông báo khi đơn được duyệt."
        )
    try:
        detail = response.json().get("detail")
    except ValueError:
        detail = None
    if response.status_code == 409 and isinstance(detail, str):
        return detail
    return "Chưa xác nhận được yêu cầu nghỉ. Vui lòng thử lại sau."
