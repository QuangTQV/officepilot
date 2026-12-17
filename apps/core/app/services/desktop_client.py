"""Typed calls from Core and agent tools to the local Desktop Agent.

Only internal code calls this, with the internal token; the model never reaches the
Desktop Agent directly. Errors come back as short Vietnamese messages written here or by
the Desktop Agent's own validation, never as page or file content.
"""

from __future__ import annotations

from typing import Any

import httpx

from apps.core.app.config import get_settings


class DesktopError(Exception):
    """The Desktop Agent is unreachable or refused the operation."""


_STATUS_TEXT = {
    403: "Tệp hoặc thư mục không nằm trong vùng được phép.",
    404: "Không tìm thấy tệp.",
    409: "Tệp đã thay đổi hoặc tệp đích đã tồn tại.",
    413: "Tệp vượt giới hạn dung lượng.",
    415: "Định dạng tệp không được hỗ trợ.",
    423: "Desktop Agent đang tạm dừng thao tác.",
}


async def desktop_call(
    endpoint: str, body: dict[str, Any] | None = None, *, timeout: float = 60
) -> dict[str, Any]:
    settings = get_settings()
    token = settings.desktop_agent_token.get_secret_value()
    if not token:
        raise DesktopError("Desktop Agent chưa được cấu hình.")
    url = f"{settings.desktop_agent_url.rstrip('/')}{endpoint}"
    headers = {"X-Internal-Token": token}
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            if body is None:
                response = await client.get(url, headers=headers)
            else:
                response = await client.post(url, headers=headers, json=body)
    except httpx.HTTPError as exc:
        raise DesktopError("Không kết nối được Desktop Agent trên máy HR.") from exc
    if response.is_success:
        result = response.json()
        return result if isinstance(result, dict) else {"result": result}
    detail = None
    if response.status_code in {422, 503}:
        try:
            raw = response.json().get("detail")
        except ValueError:
            raw = None
        if isinstance(raw, str) and len(raw) <= 200:
            detail = raw  # written by the Desktop Agent's own checks
    raise DesktopError(
        detail
        or _STATUS_TEXT.get(response.status_code)
        or "Desktop Agent không thực hiện được thao tác."
    )
