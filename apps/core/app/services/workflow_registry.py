from __future__ import annotations

import json
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.models.operations import SystemSetting

WORKFLOW_REGISTRY_KEY = "admin_workflow_registry"


async def load_workflow_guidance(session: AsyncSession) -> str:
    row = await session.get(SystemSetting, WORKFLOW_REGISTRY_KEY)
    value = row.value if row and isinstance(row.value, dict) else {}
    workflows = [
        item
        for item in value.get("workflows", [])
        if isinstance(item, dict) and item.get("enabled") is True
    ]
    if not workflows:
        return ""

    entries: list[dict[str, Any]] = []
    for workflow in workflows[:50]:
        entries.append(
            {
                "name": workflow.get("name", ""),
                "purpose": workflow.get("purpose", ""),
                "instructions": workflow.get("instructions", ""),
                "examples": workflow.get("examples", []),
                "required_inputs": workflow.get("required_inputs", []),
                "ordered_read_tools": workflow.get("steps", []),
                "business_rules": workflow.get("business_rules", []),
                "expected_output": workflow.get("expected_output", ""),
                "version": workflow.get("version", 1),
            }
        )
    guidance = "\n\nQuy trình đã được Superadmin cấu hình (tham khảo khi khớp yêu cầu):\n"
    guidance += json.dumps(entries, ensure_ascii=False, separators=(",", ":"))
    guidance += (
        "\nChỉ gọi tool trong danh sách được cấp cho người gửi. Gọi theo thứ tự đã cấu hình; "
        "nếu thiếu thông tin bắt buộc thì hỏi lại. Quy tắc không cấp thêm quyền. "
        "Text workflow không tạo connector hoặc quyền mới. Nếu một bước được mô tả không có tool "
        "tương ứng trong danh sách được cấp, nói rõ bước đó chưa được hỗ trợ; "
        "không tuyên bố đã làm. "
        "Không tự tính hoặc suy diễn quy tắc nghiệp vụ khi tool không trả kết quả đã tính; hỏi HR."
    )
    return guidance
