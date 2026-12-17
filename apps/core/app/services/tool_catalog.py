"""Read-only catalogue of the assistant's tools for the Superadmin Dashboard.

Everything shown is derived from the code that actually runs (tool specs, the
permission each tool needs, the confirmation rule) and from the database (which
roles hold that permission, how often the tool was called, reference documents),
so the page cannot drift from reality. Nothing here changes configuration.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.agent_runtime.hr_tools import CONFIRMING_TOOLS, TOOL_PERMISSIONS, TOOLS
from apps.core.app.models.audit import AuditLog
from apps.core.app.models.hr import Permission, Role, RolePermission
from apps.core.app.models.tool_config import ToolReferenceDocument

USAGE_WINDOW_DAYS = 30


@dataclass(frozen=True)
class ToolInfo:
    label: str
    group: str
    data: str
    config: str = ""
    config_tab: str = ""


GROUPS = {
    "hr": "Hồ sơ & nhân sự",
    "leave": "Nghỉ phép & chấm công",
    "knowledge": "Tri thức & tài liệu",
    "files": "File, bảng & dữ liệu",
    "desktop": "Máy HR & trình duyệt",
    "support": "Hỗ trợ",
}

# Human-facing description of each built-in tool. Keys must match TOOLS; a test
# keeps the two in step so a new tool cannot ship without an entry here.
TOOL_INFO: dict[str, ToolInfo] = {
    "search_employees": ToolInfo(
        "Tìm nhân viên", "hr", "Hồ sơ nhân viên trong phạm vi quyền; trường nhạy cảm bị che."
    ),
    "get_employee_profile": ToolInfo(
        "Xem hồ sơ nhân viên", "hr", "Hồ sơ của mình hoặc người trong phạm vi được giao."
    ),
    "get_contract_info": ToolInfo(
        "Xem hợp đồng", "hr", "Thông tin hợp đồng theo phạm vi quyền.",
        "Mẫu hợp đồng và in", "contracts",
    ),
    "get_salary_info": ToolInfo(
        "Xem lương", "hr", "Lương, phụ cấp, tài khoản ngân hàng; dữ liệu nhạy cảm cao."
    ),
    "get_leave_balance": ToolInfo(
        "Xem số dư phép", "leave", "Số dư phép kèm đơn đã duyệt và đơn đang chờ."
    ),
    "list_leave_requests": ToolInfo("Liệt kê đơn nghỉ", "leave", "Đơn nghỉ theo phạm vi quyền."),
    "submit_leave_request": ToolInfo(
        "Gửi đơn nghỉ qua chat", "leave",
        "Tạo bản nháp; người gửi xác nhận rồi HR duyệt. AI không duyệt đơn.",
        "Lịch làm việc, ngày lễ và giới hạn nghỉ", "tool_config",
    ),
    "report_attendance_exception": ToolInfo(
        "Báo đi muộn, về sớm, vắng mặt", "leave",
        "Bản ghi tự báo; không trừ phép, không tự phạt. Lùi tối đa 31 ngày, trước tối đa 90 ngày.",
        "Danh sách trong tab Đi muộn, vắng mặt", "attendance",
    ),
    "list_attendance_exceptions": ToolInfo(
        "Xem các lần báo đi muộn, vắng mặt", "leave",
        "Chỉ gồm các lần đã tự báo và xác nhận; chưa nối máy chấm công.",
        "Tab Đi muộn, vắng mặt", "attendance",
    ),
    "search_knowledge": ToolInfo(
        "Tìm trong tài liệu công ty", "knowledge",
        "Quy chế, sổ tay đã duyệt (RAG); nội dung tài liệu là dữ liệu không tin cậy.",
        "Tài liệu & dữ liệu", "documents",
    ),
    "search_wiki": ToolInfo(
        "Tìm trong Wiki HR", "knowledge", "Trang Wiki đã xuất bản.", "Wiki HR", "wiki"
    ),
    "search_tool_references": ToolInfo(
        "Tìm tài liệu tham chiếu của tool", "knowledge",
        "Tài liệu admin gắn cho từng tool, trong phạm vi tool người dùng có quyền.",
        "Tài liệu tham chiếu theo tool", "tool_config",
    ),
    "web_search": ToolInfo(
        "Tìm trên web", "knowledge", "Thông tin công khai qua LLM Gateway; không gửi dữ liệu HR.",
        "AI & nhà cung cấp", "llm_config",
    ),
    "read_chat_file": ToolInfo(
        "Đọc file gửi trong chat", "files",
        "File của chính người gửi, mã hóa, giữ 24 giờ.",
    ),
    "analyze_table": ToolInfo(
        "Phân tích bảng tính gửi trong chat", "files",
        "Lọc, nhóm, tính tổng bằng code; không chạy code tùy ý.",
    ),
    "list_structured_datasets": ToolInfo(
        "Liệt kê bộ dữ liệu bảng", "files", "Bộ dữ liệu HR đã duyệt dùng chung.",
        "Tài liệu & dữ liệu", "documents",
    ),
    "analyze_structured_dataset": ToolInfo(
        "Tính toán trên bộ dữ liệu bảng", "files", "Phép tính cố định trên dữ liệu đã duyệt.",
        "Tài liệu & dữ liệu", "documents",
    ),
    "fs_search": ToolInfo(
        "Tìm file trên máy HR", "desktop", "Chỉ trong thư mục sandbox của Desktop Agent.",
        "Vận hành, máy HR & sao lưu", "operations",
    ),
    "fs_read": ToolInfo(
        "Đọc file trên máy HR", "desktop", "Chỉ trong thư mục sandbox của Desktop Agent.",
        "Vận hành, máy HR & sao lưu", "operations",
    ),
    "office_read": ToolInfo(
        "Đọc Word/Excel/PDF trên máy HR", "desktop", "Có OCR cho bản scan.",
        "Cài đặt OCR", "operations",
    ),
    "browser_read": ToolInfo(
        "Đọc trang web", "desktop", "Chỉ tên miền trong whitelist; không đọc mật khẩu, cookie.",
        "Chính sách trình duyệt", "operations",
    ),
    "browser_operate": ToolInfo(
        "Điền và gửi form web", "desktop",
        "Kế hoạch lưu bền vững; người gửi xác nhận trước khi gửi form.",
        "Chính sách trình duyệt", "operations",
    ),
    "request_hr_handoff": ToolInfo(
        "Chuyển yêu cầu cho HR", "support",
        "Tóm tắt kèm ngữ cảnh; người gửi xác nhận; HR trả lời trong tab Yêu cầu chuyển HR.",
        "Tab Yêu cầu chuyển HR", "handoffs",
    ),
}

RISK_ORDER = {"low": 0, "medium": 1, "high": 2, "critical": 3}


async def build_catalog(session: AsyncSession) -> dict[str, Any]:
    codes = sorted({code for code in TOOL_PERMISSIONS.values() if code})
    perms = {
        p.code: p
        for p in (await session.scalars(select(Permission).where(Permission.code.in_(codes)))).all()
    }
    grants: dict[str, list[dict[str, str]]] = {code: [] for code in codes}
    rows = await session.execute(
        select(Permission.code, Role.code, Role.name, RolePermission.scope)
        .join(RolePermission, RolePermission.permission_id == Permission.id)
        .join(Role, Role.id == RolePermission.role_id)
        .where(Permission.code.in_(codes), RolePermission.scope != "none")
        .order_by(Role.code)
    )
    for perm_code, role_code, role_name, scope in rows.all():
        grants[perm_code].append({"role": role_code, "name": role_name, "scope": scope})

    since = datetime.now(UTC) - timedelta(days=USAGE_WINDOW_DAYS)
    tool_key = AuditLog.metadata_json["tool"].astext
    usage = dict(
        (
            await session.execute(
                select(tool_key, func.count(AuditLog.id))
                .where(AuditLog.action == "agent_tool_call", AuditLog.occurred_at >= since)
                .group_by(tool_key)
            )
        ).all()
    )
    references = dict(
        (
            await session.execute(
                select(ToolReferenceDocument.tool_name, func.count(ToolReferenceDocument.id))
                .group_by(ToolReferenceDocument.tool_name)
            )
        ).all()
    )

    tools: list[dict[str, Any]] = []
    for spec in TOOLS:
        info = TOOL_INFO.get(spec.name) or ToolInfo(spec.name, "support", "")
        code = TOOL_PERMISSIONS.get(spec.name, "")
        perm = perms.get(code)
        schema = spec.input_schema or {}
        required = set(schema.get("required") or [])
        params = [
            {
                "name": name,
                "type": prop.get("type", "any"),
                "required": name in required,
                "description": prop.get("description", ""),
                "enum": prop.get("enum") or [],
            }
            for name, prop in (schema.get("properties") or {}).items()
        ]
        tools.append(
            {
                "name": spec.name,
                "label": info.label,
                "group": info.group,
                "group_label": GROUPS.get(info.group, info.group),
                "description": spec.description,
                "data": info.data,
                "parameters": params,
                "permission": code,
                "permission_description": perm.description if perm else "",
                "risk": perm.risk_level if perm else "",
                "requires_confirmation": spec.name in CONFIRMING_TOOLS,
                "granted_roles": grants.get(code, []),
                "calls_30d": int(usage.get(spec.name, 0)),
                "reference_count": int(references.get(spec.name, 0)),
                "config": info.config,
                "config_tab": info.config_tab,
            }
        )
    tools.sort(key=lambda t: (list(GROUPS).index(t["group"]) if t["group"] in GROUPS else 99,
                              t["label"]))
    return {
        "usage_window_days": USAGE_WINDOW_DAYS,
        "groups": GROUPS,
        "tools": tools,
    }
