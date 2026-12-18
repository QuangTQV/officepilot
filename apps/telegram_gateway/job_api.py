import logging
import os
import uuid
from typing import Any
from urllib.parse import urlparse

import httpx
from dotenv import load_dotenv

load_dotenv()
logger = logging.getLogger("officepilot.gateway.job_api")
CORE_API_URL = os.getenv("CORE_API_URL", "http://127.0.0.1:8000/api/v1").rstrip("/")


async def post_job_api(
    path: str, payload: dict[str, Any], *, timeout: float = 10
) -> httpx.Response | None:
    token = os.getenv("INTERNAL_TOKEN", "")
    if not token:
        return None
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            return await client.post(
                f"{CORE_API_URL}{path}",
                headers={"X-Internal-Token": token},
                json=payload,
            )
    except httpx.HTTPError:
        return None


DEFAULT_FILE_REQUEST = "Đọc và tóm tắt nội dung file này giúp tôi."
DEFAULT_IMAGE_REQUEST = "Đọc và mô tả nội dung ảnh này giúp tôi."


async def post_chat_file(
    platform: str, platform_user_id: int, bot: str, filename: str, content: bytes
) -> httpx.Response | None:
    """Hand a file to Core so the assistant can read it in this person's next job."""
    token = os.getenv("INTERNAL_TOKEN", "")
    if not token:
        return None
    try:
        async with httpx.AsyncClient(timeout=90) as client:
            return await client.post(
                f"{CORE_API_URL}/chat-files",
                headers={"X-Internal-Token": token},
                data={
                    "platform": platform,
                    "bot": bot,
                    f"{platform}_user_id": str(platform_user_id),
                },
                files={"file": (filename, content, "application/octet-stream")},
            )
    except httpx.HTTPError:
        return None


def chat_file_error(response: httpx.Response | None) -> str:
    if response is None:
        return "Chưa gửi được file cho trợ lý. Vui lòng thử lại sau."
    if response.status_code == 403:
        return "Anh/chị chưa được cấp quyền gửi file cho trợ lý."
    if response.status_code == 422:
        try:
            detail = response.json().get("detail")
        except ValueError:
            detail = None
        if isinstance(detail, str) and len(detail) < 200:
            return detail
    return "Trợ lý chưa đọc được file này. Hỗ trợ PDF, DOCX, XLSX, CSV, TXT, MD, ảnh; tối đa 20 MB."


def needs_ack(result: dict[str, Any]) -> bool:
    """Whether to post a receipt: the worker's live reply already shows a job it starts now."""
    position = result.get("queue_position")
    if os.getenv("LIVE_REPLY_ENABLED", "true").strip().lower() in {"0", "false", "no"}:
        return True
    return not (isinstance(position, int) and position <= 1)


def ack_text(result: dict[str, Any], *, via_dm: bool = False) -> str:
    """Short receipt for a queued request showing queue order; answer follows in chat."""
    position = result.get("queue_position")
    tail = (
        "Kết quả sẽ được gửi qua tin nhắn riêng (DM)."
        if via_dm
        else "Trợ lý sẽ trả lời tại đây."
    )
    if isinstance(position, int) and position > 1:
        ahead = position - 1
        return (
            f"Đã nhận yêu cầu. Thứ tự hàng chờ của anh/chị: #{position} "
            f"(còn {ahead} yêu cầu trước anh/chị). {tail}"
        )
    if isinstance(position, int) and position == 1:
        if via_dm:
            return (
                "Đã nhận yêu cầu. Thứ tự hàng chờ của anh/chị: #1 (trợ lý đang xử lý ngay). "
                "Kết quả sẽ được gửi qua tin nhắn riêng (DM)."
            )
        return "Đã nhận yêu cầu. Thứ tự hàng chờ của anh/chị: #1 (trợ lý đang xử lý ngay)."
    if via_dm:
        return "Đã nhận yêu cầu. Trợ lý đang xử lý. Kết quả sẽ được gửi qua tin nhắn riêng (DM)."
    return "Đã nhận yêu cầu. Trợ lý đang xử lý."


def format_job_status(data: dict[str, Any]) -> str:
    lines: list[str] = []
    running = data.get("running")
    if running:
        lines.append("Đang xử lý yêu cầu hiện tại của anh/chị.")
    for job in data.get("queued", []):
        position = job.get("queue_position")
        if isinstance(position, int) and position > 1:
            lines.append(f"Đang chờ: #{position} (còn {position - 1} yêu cầu trước anh/chị).")
        elif isinstance(position, int):
            lines.append(f"Đang chờ: #{position}.")
        else:
            lines.append("Đang chờ xử lý.")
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
        return "Anh/chị không có yêu cầu đang chờ hoặc đang chạy."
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


# Chrome may need a while to load the page and run every confirmed step.
BROWSER_CONFIRM_TIMEOUT = 180.0
# Drafting a paper renders a Word file, converts it to PDF and uploads it to the chat.
ACTION_CONFIRM_TIMEOUT = 120.0


async def confirm_browser_action(
    platform: str, platform_user_id: int, code: str
) -> httpx.Response | None:
    return await post_job_api(
        "/desktop/browser/confirm",
        {"platform": platform, f"{platform}_user_id": platform_user_id, "code": code.upper()},
        timeout=BROWSER_CONFIRM_TIMEOUT,
    )


async def confirm_latest_browser_action(
    platform: str, platform_user_id: int
) -> httpx.Response | None:
    return await post_job_api(
        "/desktop/browser/confirm-latest",
        {"platform": platform, f"{platform}_user_id": platform_user_id},
        timeout=BROWSER_CONFIRM_TIMEOUT,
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
            "HR sẽ trả lời anh/chị qua chat."
        )
    try:
        detail = response.json().get("detail")
    except ValueError:
        detail = None
    if response.status_code == 409 and isinstance(detail, str):
        return detail
    return "Chưa chuyển được yêu cầu cho HR. Vui lòng thử lại sau."


async def confirm_attendance(
    platform: str, platform_user_id: int, code: str
) -> httpx.Response | None:
    return await post_job_api(
        "/attendance/confirm",
        {"platform": platform, f"{platform}_user_id": platform_user_id, "code": code.upper()},
    )


async def confirm_agent_action(
    platform: str, platform_user_id: int, code: str
) -> httpx.Response | None:
    return await post_job_api(
        "/agent-actions/confirm",
        {"platform": platform, f"{platform}_user_id": platform_user_id, "code": code.upper()},
        timeout=ACTION_CONFIRM_TIMEOUT,
    )


def format_agent_action_confirmation(response: httpx.Response) -> str:
    try:
        data = response.json()
    except ValueError:
        data = {}
    if response.is_success:
        return str(data.get("message") or "Đã thực hiện.")[:500]
    detail = data.get("detail") if isinstance(data, dict) else None
    if response.status_code == 409 and isinstance(detail, str):
        return detail
    return "Chưa thực hiện được. Vui lòng thử lại sau."


def format_attendance_confirmation(response: httpx.Response) -> str:
    if response.is_success:
        summary = str(response.json().get("summary") or "")[:200]
        return f"Đã ghi nhận: {summary}. HR sẽ xem trong bảng theo dõi chấm công."
    try:
        detail = response.json().get("detail")
    except ValueError:
        detail = None
    if response.status_code == 409 and isinstance(detail, str):
        return detail
    return "Chưa ghi nhận được. Vui lòng thử lại sau."


def format_browser_confirmation(response: httpx.Response | None) -> str:
    if response is None:
        return "Chưa kết nối được hệ thống. Vui lòng thử lại sau."
    if response.is_success:
        data = response.json()
        host = urlparse(str(data.get("url") or "")).hostname
        title = str(data.get("title") or host or "website")[:120]
        if data.get("submitted"):
            return f"Đã thực hiện thao tác đã xác nhận trên trang “{title}”."
        return (
            f"Đã điền sẵn trên trang “{title}” và để tab mở trong Chrome; "
            "hãy tự kiểm tra rồi gửi biểu mẫu."
        )
    if response.status_code == 422:
        try:
            detail = response.json().get("detail")
        except ValueError:
            detail = None
        if isinstance(detail, str) and detail.startswith("Bước "):
            return f"Chưa hoàn tất thao tác web: {detail}"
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
            "HR sẽ xác minh và duyệt; anh/chị sẽ nhận thông báo khi đơn được duyệt."
        )
    try:
        detail = response.json().get("detail")
    except ValueError:
        detail = None
    if response.status_code == 409 and isinstance(detail, str):
        return detail
    return "Chưa xác nhận được yêu cầu nghỉ. Vui lòng thử lại sau."


CODE_PATTERN = r"[A-HJ-NP-Z2-9]{8}"
BUTTON_PREFIX = "op"


def confirmation_buttons_data(code: str) -> tuple[str, str]:
    """Callback ids for the "Xác nhận" and "Hủy" buttons under a confirmation message."""
    code = code.upper()
    return f"{BUTTON_PREFIX}:confirm:{code}", f"{BUTTON_PREFIX}:cancel:{code}"


def parse_button_data(data: str | None) -> tuple[str, str] | None:
    import re

    match = re.fullmatch(rf"{BUTTON_PREFIX}:(confirm|cancel):({CODE_PATTERN})", data or "")
    return (match.group(1), match.group(2)) if match else None


def parse_feedback_data(data: str | None) -> tuple[str, str] | None:
    """("up"|"down", job id hex) from a 👍/👎 button; anything else is ignored."""
    import re

    match = re.fullmatch(r"fb:(up|down):([0-9a-f]{32})", data or "")
    return (match.group(1), match.group(2)) if match else None


async def send_feedback(platform: str, platform_user_id: int, bot: str, data: str) -> str:
    return (await record_feedback(platform, platform_user_id, bot, data))[1]


async def record_feedback(
    platform: str, platform_user_id: int, bot: str, data: str
) -> tuple[bool, str]:
    """Send a 👍/👎 to Core; returns (recorded, text to show the user)."""
    parsed = parse_feedback_data(data)
    if parsed is None:
        return False, "Không ghi nhận được phản hồi."
    rating, job_hex = parsed
    response = await post_job_api(
        "/jobs/feedback",
        {
            "platform": platform,
            f"{platform}_user_id": platform_user_id,
            "bot": bot,
            "job_id": str(uuid.UUID(hex=job_hex)),
            "rating": rating,
        },
    )
    if response is None or not response.is_success:
        logger.warning(
            "Feedback not recorded: platform=%s bot=%s status=%s",
            platform,
            bot,
            None if response is None else response.status_code,
        )
        return False, "Chưa ghi nhận được phản hồi, anh/chị thử lại sau nhé."
    if rating == "up":
        return True, "Cảm ơn anh/chị! Phản hồi đã được ghi nhận."
    return True, (
        "Cảm ơn anh/chị đã báo. HR sẽ xem lại câu trả lời này. Nếu cần gấp, hãy nhắn "
        '"chuyển HR" kèm nội dung để được hỗ trợ trực tiếp.'
    )


async def confirm_by_code(
    platform: str, platform_user_id: int, code: str | None, *, max_chars: int = 3500
) -> str:
    """Run the confirmation chain: MCP, leave, attendance, action, handoff, then browser."""
    if code is None:
        return format_browser_confirmation(
            await confirm_latest_browser_action(platform, platform_user_id)
        )
    mcp_response = await confirm_mcp_tool(platform, platform_user_id, code)
    if mcp_response is not None and mcp_response.status_code != 404:
        if mcp_response.is_success:
            result = mcp_response.json()
            return (
                "Đã thực hiện thao tác MCP đã xác nhận.\n"
                + str(result.get("untrusted_result", "MCP server đã hoàn tất."))[:max_chars]
            )
        return "Không thể thực hiện: yêu cầu đã hết hạn, bị thu hồi hoặc dữ liệu không còn hợp lệ."
    leave_response = await confirm_leave_submission(platform, platform_user_id, code)
    if leave_response is not None and leave_response.status_code != 404:
        return format_leave_confirmation(leave_response)
    attendance_response = await confirm_attendance(platform, platform_user_id, code)
    if attendance_response is not None and attendance_response.status_code != 404:
        return format_attendance_confirmation(attendance_response)
    action_response = await confirm_agent_action(platform, platform_user_id, code)
    if action_response is not None and action_response.status_code != 404:
        return format_agent_action_confirmation(action_response)
    handoff_response = await confirm_hr_handoff(platform, platform_user_id, code)
    if handoff_response is not None and handoff_response.status_code != 404:
        return format_handoff_confirmation(handoff_response)
    browser_response = await confirm_browser_action(platform, platform_user_id, code)
    if browser_response is not None and _no_pending_browser_action(browser_response):
        return NO_PENDING_CONFIRMATION
    return format_browser_confirmation(browser_response)


NO_PENDING_CONFIRMATION = (
    "Không có thao tác nào đang chờ xác nhận với mã này: mã có thể đã hết hạn (15 phút) "
    "hoặc đã được dùng. Hãy gửi lại yêu cầu để nhận mã mới."
)


def _no_pending_browser_action(response: httpx.Response) -> bool:
    """The code matched nothing: unknown, or the sender cannot use web actions at all."""
    if response.status_code == 404:
        return True
    if response.status_code != 403:
        return False
    try:
        detail = str(response.json().get("detail", ""))
    except ValueError:
        return False
    return "chưa được cấp quyền thao tác" in detail


async def cancel_by_code(platform: str, platform_user_id: int, code: str) -> str:
    response = await post_job_api(
        "/confirmations/cancel",
        {"platform": platform, f"{platform}_user_id": platform_user_id, "code": code.upper()},
    )
    if response is None:
        return "Chưa kết nối được hệ thống. Vui lòng thử lại sau."
    if response.is_success:
        return "Đã hủy, thao tác sẽ không được thực hiện."
    if response.status_code == 409:
        return "Thao tác này đã được xử lý nên không hủy được."
    if response.status_code == 404:
        return "Không có thao tác nào đang chờ với mã này."
    return "Chưa hủy được. Vui lòng thử lại sau."
