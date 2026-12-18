"""Self-service and HR work tools: follow up, withdraw, request, remind, report.

Every tool works on the sender's own data or within the scope their role grants;
the checks are here in code, not in the prompt. Tools that change something either
return a confirmation code (``agent_actions``/``hr_handoffs``) or only touch the
sender's own reminders and HR's own checklist, and every change is audited.
"""

from __future__ import annotations

import os
import re
import unicodedata
import uuid
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import PureWindowsPath
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.config import get_settings
from apps.core.app.models.actions import ChatOutbox, RecurringTaskCompletion
from apps.core.app.models.assistant import HrHandoff
from apps.core.app.models.email import VerificationItem
from apps.core.app.models.hr import (
    AttendanceException,
    Department,
    Employee,
    EmployeeContract,
    EmployeeVehicle,
    LeaveRequest,
    RecurringTask,
    User,
    UserScopeDepartment,
)
from apps.core.app.rbac.authorize import authorize, effective_permissions
from apps.core.app.security.crypto import decrypt_field
from apps.core.app.services import (
    agent_actions,
    attendance,
    chat_outbox,
    company_events,
    desktop_client,
    hr_documents,
    hr_handoffs,
    usage_help,
)
from apps.core.app.services.audit import append_audit
from apps.core.app.services.leave_calendar import count_workdays
from apps.core.app.services.leave_submissions import describe_period
from apps.core.app.services.recurring_tasks import WEEKDAYS, describe_rule, occurs_on
from apps.core.app.services.tool_configuration import (
    get_leave_calendar_config,
    get_leave_chat_config,
)
from packages.llm_gateway import ToolSpec

_DATE = {"type": "string", "minLength": 10, "maxLength": 10}

GET_MY_REQUESTS = ToolSpec(
    name="get_my_requests",
    description=(
        "Xem các yêu cầu của chính người gửi và trạng thái: đơn nghỉ chờ HR, đơn nghỉ đã duyệt "
        "sắp tới, báo đi muộn/vắng mặt, yêu cầu chuyển HR, lời nhắc đã hẹn. Trả kèm id để hủy."
    ),
    input_schema={"type": "object", "properties": {}, "additionalProperties": False},
)
CANCEL_MY_REQUEST = ToolSpec(
    name="cancel_my_request",
    description=(
        "Soạn hủy một yêu cầu của chính người gửi (lấy target và id từ get_my_requests): "
        "rút đơn nghỉ đang chờ HR, xin HR hủy đơn nghỉ đã duyệt (HR quyết định), hủy báo đi "
        "muộn/vắng mặt HR chưa xem, hủy lời nhắc. Trả mã xác nhận; chưa hủy ngay."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "target": {"type": "string", "enum": list(agent_actions.CANCEL_TARGETS)},
            "id": {"type": "string", "minLength": 36, "maxLength": 36},
        },
        "required": ["target", "id"],
        "additionalProperties": False,
    },
)
REQUEST_PROFILE_UPDATE = ToolSpec(
    name="request_profile_update",
    description=(
        "Soạn yêu cầu HR cập nhật thông tin cá nhân của chính người gửi (số điện thoại, email "
        "cá nhân, địa chỉ, tài khoản ngân hàng, người liên hệ khẩn cấp). HR kiểm tra rồi mới "
        "sửa hồ sơ. Trả mã xác nhận."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "field": {
                "type": "string",
                "enum": [
                    "phone",
                    "personal_email",
                    "address",
                    "bank_account",
                    "emergency_contact",
                    "other",
                ],
            },
            "new_value": {"type": "string", "minLength": 2, "maxLength": 300},
            "note": {"type": "string", "maxLength": 300},
        },
        "required": ["field", "new_value"],
        "additionalProperties": False,
    },
)
REGISTER_PARKING = ToolSpec(
    name="register_parking",
    description=(
        "Soạn yêu cầu HR đăng ký hoặc đổi xe gửi tháng cho chính người gửi. HR duyệt rồi mới "
        "thêm vào danh sách vé tháng. Trả mã xác nhận."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "vehicle_type": {"type": "string", "enum": ["motorbike", "car", "bicycle", "other"]},
            "license_plate": {"type": "string", "minLength": 4, "maxLength": 20},
            "color": {"type": "string", "maxLength": 40},
            "brand_model": {"type": "string", "maxLength": 80},
            "action": {"type": "string", "enum": ["register", "change", "stop"]},
        },
        "required": ["vehicle_type", "license_plate"],
        "additionalProperties": False,
    },
)
REQUEST_HR_DOCUMENT = ToolSpec(
    name="request_hr_document",
    description=(
        "Soạn yêu cầu HR cấp giấy tờ cho chính người gửi: giấy xác nhận công tác, xác nhận thu "
        "nhập, bản sao hợp đồng, giấy khác. HR chuẩn bị và ký. Trả mã xác nhận."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "document": {
                "type": "string",
                "enum": [
                    "employment_confirmation",
                    "income_confirmation",
                    "contract_copy",
                    "other",
                ],
            },
            "purpose": {"type": "string", "minLength": 2, "maxLength": 300},
            "copies": {"type": "integer", "minimum": 1, "maximum": 5},
            "needed_by": {**_DATE, "description": "Ngày cần, YYYY-MM-DD, nếu người gửi nói."},
        },
        "required": ["document", "purpose"],
        "additionalProperties": False,
    },
)
GET_MY_VEHICLES = ToolSpec(
    name="get_my_vehicles",
    description="Xem xe gửi tháng đã đăng ký của chính người gửi (biển số đã che một phần).",
    input_schema={"type": "object", "properties": {}, "additionalProperties": False},
)
COUNT_WORKING_DAYS = ToolSpec(
    name="count_working_days",
    description=(
        "Đếm số ngày công trong một khoảng theo lịch làm việc và ngày lễ công ty đã cấu hình. "
        "Dùng khi hỏi nghỉ từ ngày A đến B mất mấy ngày phép; không tự đếm."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "start_date": _DATE,
            "end_date": _DATE,
            "start_session": {"type": "string", "enum": ["full", "am", "pm"]},
            "end_session": {"type": "string", "enum": ["full", "am", "pm"]},
        },
        "required": ["start_date", "end_date"],
        "additionalProperties": False,
    },
)
SCHEDULE_REMINDER = ToolSpec(
    name="schedule_reminder",
    description=(
        "Hẹn gửi lời nhắc cho chính người gửi qua chat vào một thời điểm, giờ Việt Nam. "
        "Ghi ngay, hủy được bằng cancel_my_request."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "text": {"type": "string", "minLength": 2, "maxLength": 500},
            "remind_at": {
                "type": "string",
                "minLength": 16,
                "maxLength": 16,
                "description": "YYYY-MM-DD HH:MM",
            },
        },
        "required": ["text", "remind_at"],
        "additionalProperties": False,
    },
)
LIST_RECURRING_TASKS = ToolSpec(
    name="list_recurring_tasks",
    description=(
        "Việc định kỳ HCNS đến hạn trong ngày (mặc định hôm nay) hoặc vài ngày tới, kèm trạng "
        "thái đã làm. Trả task_id và occurrence để đánh dấu đã làm."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "date": _DATE,
            "days": {"type": "integer", "minimum": 1, "maximum": 14},
        },
        "additionalProperties": False,
    },
)
MARK_RECURRING_TASK_DONE = ToolSpec(
    name="mark_recurring_task_done",
    description="Đánh dấu một lần của việc định kỳ HCNS là đã làm hoặc chưa làm.",
    input_schema={
        "type": "object",
        "properties": {
            "task_id": {"type": "string", "minLength": 36, "maxLength": 36},
            "occurrence": _DATE,
            "done": {"type": "boolean"},
            "note": {"type": "string", "maxLength": 300},
        },
        "required": ["task_id", "occurrence"],
        "additionalProperties": False,
    },
)
LIST_PENDING_WORK = ToolSpec(
    name="list_pending_work",
    description=(
        "Việc HR đang chờ trong phạm vi quyền: đơn nghỉ cần xác minh, yêu cầu chuyển HR chưa "
        "trả lời (kèm id), báo đi muộn chưa xem, hợp đồng hết hạn trong 30 ngày."
    ),
    input_schema={"type": "object", "properties": {}, "additionalProperties": False},
)
HR_MONTHLY_SUMMARY = ToolSpec(
    name="hr_monthly_summary",
    description=(
        "Tổng hợp tháng trong phạm vi quyền: số lần báo đi muộn/về sớm/vắng mặt theo loại và "
        "theo nhân viên, số đơn nghỉ đã duyệt và tổng ngày nghỉ."
    ),
    input_schema={
        "type": "object",
        "properties": {"month": {"type": "string", "minLength": 7, "maxLength": 7}},
        "additionalProperties": False,
    },
)
REPLY_HR_HANDOFF = ToolSpec(
    name="reply_hr_handoff",
    description=(
        "HR soạn câu trả lời cho một yêu cầu chuyển HR (id từ list_pending_work); nhân viên "
        "nhận qua chat sau khi HR xác nhận mã."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "handoff_id": {"type": "string", "minLength": 36, "maxLength": 36},
            "reply": {"type": "string", "minLength": 2, "maxLength": 2000},
        },
        "required": ["handoff_id", "reply"],
        "additionalProperties": False,
    },
)
SEND_ANNOUNCEMENT = ToolSpec(
    name="send_announcement",
    description=(
        "HR soạn thông báo gửi qua chat cho nhân viên đã liên kết: cả công ty trong phạm vi "
        "quyền, một phòng ban (department_name) hoặc một nhóm (employee_group, ví dụ "
        "'thực tập', 'part-time'). Gửi sau khi xác nhận mã. Nghỉ lễ, sự kiện công ty thì dùng "
        "announce_company_event để còn lưu lại tra cứu."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "text": {"type": "string", "minLength": 5, "maxLength": 1500},
            "department_name": {"type": "string", "maxLength": 200},
            "employee_group": {"type": "string", "maxLength": 60},
        },
        "required": ["text"],
        "additionalProperties": False,
    },
)

ANNOUNCE_COMPANY_EVENT = ToolSpec(
    name="announce_company_event",
    description=(
        "HR đăng nghỉ lễ, sự kiện hoặc thông báo của công ty: lưu vào lịch sử để nhân viên "
        "hỏi lại được và (mặc định) gửi tin cho nhân viên đã liên kết. Nghỉ lễ (kind=holiday "
        "hoặc is_day_off) không tính ngày công khi đếm ngày nghỉ phép. Trả mã xác nhận."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "title": {"type": "string", "minLength": 3, "maxLength": 200},
            "kind": {"type": "string", "enum": ["holiday", "event", "notice"]},
            "start_date": {**_DATE, "description": "YYYY-MM-DD"},
            "end_date": {**_DATE, "description": "YYYY-MM-DD; bỏ trống nếu một ngày."},
            "details": {"type": "string", "maxLength": 2000},
            "is_day_off": {"type": "boolean"},
            "notify": {"type": "boolean", "description": "Gửi tin cho nhân viên; mặc định có."},
            "department_name": {"type": "string", "maxLength": 200},
        },
        "required": ["title", "kind", "start_date"],
        "additionalProperties": False,
    },
)
LIST_COMPANY_EVENTS = ToolSpec(
    name="list_company_events",
    description=(
        "Tra cứu lịch nghỉ lễ, sự kiện, thông báo HR đã đăng (ví dụ 'Tết nghỉ mấy ngày', "
        "'tháng này có sự kiện gì'). Mặc định từ 30 ngày trước đến 6 tháng tới."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "from_date": {**_DATE, "description": "YYYY-MM-DD"},
            "to_date": {**_DATE, "description": "YYYY-MM-DD"},
            "keyword": {"type": "string", "maxLength": 100},
        },
        "additionalProperties": False,
    },
)
LIST_DOCUMENT_TEMPLATES = ToolSpec(
    name="list_document_templates",
    description=(
        "Xem các mẫu giấy tờ Word người gửi được soạn (đơn xin nghỉ việc, biên bản bàn giao, "
        "quyết định…), kèm mã mẫu và các trường người gửi phải cung cấp. Gọi trước "
        "draft_document."
    ),
    input_schema={"type": "object", "properties": {}, "additionalProperties": False},
)
DRAFT_DOCUMENT = ToolSpec(
    name="draft_document",
    description=(
        "Soạn một giấy tờ từ mẫu Word đã đăng ký. Họ tên, mã NV, chức vụ, phòng ban, ngày lập "
        "lấy tự động từ hồ sơ; chỉ truyền trong fields các trường mẫu yêu cầu (tên trường "
        "lấy từ list_document_templates), đúng lời người gửi, không tự bịa. Bỏ employee_code "
        "khi soạn cho chính người gửi. Trả mã xác nhận; file được gửi sau khi xác nhận."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "template_code": {"type": "string", "minLength": 2, "maxLength": 80},
            "employee_code": {
                "type": "string",
                "maxLength": 40,
                "description": "Chỉ khi HR soạn cho nhân viên khác.",
            },
            "fields": {
                "type": "object",
                "additionalProperties": {"type": "string", "maxLength": 500},
            },
        },
        "required": ["template_code"],
        "additionalProperties": False,
    },
)
GET_USAGE_HELP = ToolSpec(
    name="get_usage_help",
    description=(
        "Tra hướng dẫn sử dụng trợ lý này, Dashboard và cách cấu hình hệ thống (liên kết "
        "tài khoản, các lệnh của trợ lý trên Telegram/Discord, xin nghỉ, đi muộn, giấy tờ, "
        "duyệt đơn, Gmail, sao lưu, quyền…). "
        "Dùng khi người hỏi muốn biết làm thế nào, bấm ở đâu, cấu hình gì; không dùng cho "
        "quy chế, chính sách công ty (dùng search_knowledge)."
    ),
    input_schema={
        "type": "object",
        "properties": {"question": {"type": "string", "minLength": 2, "maxLength": 300}},
        "required": ["question"],
        "additionalProperties": False,
    },
)
_OUTPUT_NAME = {"type": "string", "minLength": 5, "maxLength": 120}
EDIT_SPREADSHEET = ToolSpec(
    name="edit_spreadsheet",
    description=(
        "Sửa giá trị một số ô trong file Excel (.xlsx) nằm trong thư mục HR_AI/workspace trên máy "
        "HR, lưu thành file MỚI (output_name, đuôi .xlsx), file gốc giữ nguyên. Không nhận công "
        "thức (giá trị bắt đầu bằng '='). Khi sửa theo người/điều kiện (\"dòng của DEMO-02\", "
        "\"ai đi muộn từ 3 lần\"), KHÔNG tự đếm số dòng: dùng column (cột cần ghi, chữ cột hoặc "
        "tên tiêu đề) + where {column, op, value}; hệ thống tự tìm mọi dòng thỏa điều kiện. Chỉ "
        "dùng cell khi người gửi nói rõ địa chỉ ô. Giá trị ghi đúng nguyên văn người gửi. Trả mã "
        "xác nhận."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "source_path": {"type": "string", "minLength": 5, "maxLength": 1000},
            "output_name": _OUTPUT_NAME,
            "edits": {
                "type": "array",
                "minItems": 1,
                "maxItems": 50,
                "items": {
                    "type": "object",
                    "properties": {
                        "sheet": {"type": "string", "minLength": 1, "maxLength": 100},
                        "cell": {"type": "string", "pattern": "^[A-Za-z]{1,3}[1-9][0-9]{0,6}$"},
                        "column": {"type": "string", "minLength": 1, "maxLength": 100},
                        "where": {
                            "type": "object",
                            "properties": {
                                "column": {"type": "string", "minLength": 1, "maxLength": 100},
                                "op": {
                                    "type": "string",
                                    "enum": ["eq", "ne", "gt", "gte", "lt", "lte", "contains"],
                                },
                                "value": {"type": ["string", "number"]},
                            },
                            "required": ["column", "op", "value"],
                            "additionalProperties": False,
                        },
                        "value": {"type": ["string", "number", "boolean", "null"]},
                    },
                    "required": ["sheet", "value"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["source_path", "output_name", "edits"],
        "additionalProperties": False,
    },
)
TRANSFORM_PDF = ToolSpec(
    name="transform_pdf",
    description=(
        "Ghép nhiều PDF (merge), xoay (rotate, rotation 90/180/270) hoặc tách lấy một số trang "
        "(extract_pages, pages đánh số từ 1) các file PDF trên máy HR; kết quả là file PDF MỚI "
        "output_name trong HR_AI/workspace, file gốc giữ nguyên. Trả mã xác nhận."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "operation": {"type": "string", "enum": ["merge", "rotate", "extract_pages"]},
            "input_paths": {
                "type": "array",
                "minItems": 1,
                "maxItems": 10,
                "items": {"type": "string", "minLength": 5, "maxLength": 1000},
            },
            "output_name": _OUTPUT_NAME,
            "pages": {
                "type": "array",
                "maxItems": 200,
                "items": {"type": "integer", "minimum": 1, "maximum": 5000},
            },
            "rotation": {"type": "integer", "enum": [90, 180, 270]},
        },
        "required": ["operation", "input_paths", "output_name"],
        "additionalProperties": False,
    },
)
LIST_PRINTERS = ToolSpec(
    name="list_printers",
    description="Xem danh sách máy in đang kết nối với máy HR.",
    input_schema={"type": "object", "properties": {}, "additionalProperties": False},
)
PRINT_DOCUMENT = ToolSpec(
    name="print_document",
    description=(
        "In một file PDF/DOCX trên máy HR (thư mục HR_AI/contracts, HR_AI/documents hoặc "
        "HR_AI/workspace). Bỏ printer_name khi người gửi không nói máy in: nếu máy HR chỉ có một "
        "máy in thì dùng máy đó, nếu nhiều thì hỏi lại. copies từ 1 đến 5. In giấy tờ đã có "
        "(\"in biên bản/hợp đồng của X\"): tìm file bằng fs_search trước (có cả PDF và DOCX "
        "cùng tên thì in bản PDF, không hỏi lại), chỉ soạn mới khi "
        "không tìm thấy và người gửi muốn soạn. Trả mã xác nhận; chỉ gửi lệnh in sau khi "
        "người gửi xác nhận."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "path": {"type": "string", "minLength": 5, "maxLength": 1000},
            "printer_name": {"type": "string", "minLength": 1, "maxLength": 250},
            "copies": {"type": "integer", "minimum": 1, "maximum": 5},
        },
        "required": ["path"],
        "additionalProperties": False,
    },
)
ACTION_TOOLS = [
    GET_MY_REQUESTS,
    CANCEL_MY_REQUEST,
    REQUEST_PROFILE_UPDATE,
    REGISTER_PARKING,
    REQUEST_HR_DOCUMENT,
    GET_MY_VEHICLES,
    COUNT_WORKING_DAYS,
    SCHEDULE_REMINDER,
    LIST_RECURRING_TASKS,
    MARK_RECURRING_TASK_DONE,
    LIST_PENDING_WORK,
    HR_MONTHLY_SUMMARY,
    REPLY_HR_HANDOFF,
    SEND_ANNOUNCEMENT,
    LIST_DOCUMENT_TEMPLATES,
    DRAFT_DOCUMENT,
    ANNOUNCE_COMPANY_EVENT,
    LIST_COMPANY_EVENTS,
    EDIT_SPREADSHEET,
    TRANSFORM_PDF,
    LIST_PRINTERS,
    PRINT_DOCUMENT,
    GET_USAGE_HELP,
]
ACTION_TOOL_PERMISSIONS = {
    "get_my_requests": "hr.handoff.request",
    "cancel_my_request": "hr.handoff.request",
    "request_profile_update": "hr.handoff.request",
    "register_parking": "hr.handoff.request",
    "request_hr_document": "hr.handoff.request",
    "get_my_vehicles": "hr.profile.read",
    "count_working_days": "hr.handoff.request",
    "schedule_reminder": "hr.handoff.request",
    "list_recurring_tasks": "tasks.recurring.manage",
    "mark_recurring_task_done": "tasks.recurring.manage",
    "list_pending_work": "leave.verify.resolve",
    "hr_monthly_summary": "attendance.exception.manage",
    "reply_hr_handoff": "hr.handoff.manage",
    "send_announcement": agent_actions.ANNOUNCE_PERMISSION,
    "list_document_templates": hr_documents.PERMISSION,
    "draft_document": hr_documents.PERMISSION,
    "announce_company_event": agent_actions.ANNOUNCE_PERMISSION,
    "list_company_events": "hr.handoff.request",
    "edit_spreadsheet": "desktop.files.write",
    "transform_pdf": "desktop.files.write",
    "list_printers": "documents.print",
    "print_document": "documents.print",
    "get_usage_help": "hr.handoff.request",
}
ACTION_CONFIRMING_TOOLS = frozenset(
    {
        "cancel_my_request",
        "request_profile_update",
        "register_parking",
        "request_hr_document",
        "reply_hr_handoff",
        "send_announcement",
        "draft_document",
        "announce_company_event",
        "edit_spreadsheet",
        "transform_pdf",
        "print_document",
    }
)
ACTION_TOOL_NAMES = frozenset(ACTION_TOOL_PERMISSIONS)

FIELD_LABELS = {
    "phone": "số điện thoại",
    "personal_email": "email cá nhân",
    "address": "địa chỉ",
    "bank_account": "tài khoản ngân hàng",
    "emergency_contact": "người liên hệ khẩn cấp",
    "other": "thông tin khác",
}
VEHICLE_LABELS = {"motorbike": "xe máy", "car": "ô tô", "bicycle": "xe đạp", "other": "xe khác"}
PARKING_ACTIONS = {"register": "Đăng ký", "change": "Đổi", "stop": "Ngừng"}
DOCUMENT_LABELS = {
    "employment_confirmation": "Giấy xác nhận công tác",
    "income_confirmation": "Giấy xác nhận thu nhập",
    "contract_copy": "Bản sao hợp đồng lao động",
    "other": "Giấy tờ khác",
}
CANCEL_PERMISSIONS = {
    "leave_submission": "leave.request.submit",
    "approved_leave": "leave.request.submit",
    "attendance": "attendance.exception.submit",
}


def _today() -> date:
    return datetime.now(ZoneInfo(os.getenv("TZ", "Asia/Ho_Chi_Minh"))).date()


def _parse_date(value: str | None, default: date) -> date:
    if not value:
        return default
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("Ngày phải có dạng YYYY-MM-DD.") from exc


def _confirmation(prepared: dict[str, Any], note: str) -> dict[str, Any]:
    return {**prepared, "note": note}


async def _handoff_request(
    session: AsyncSession,
    user: User,
    category: str,
    summary: str,
    platform: str | None,
    platform_user_id: int | None,
    note: str,
) -> dict[str, Any]:
    if not platform or not platform_user_id:
        return {"error": "Chỉ gửi được từ Telegram hoặc Discord đã liên kết."}
    try:
        draft = await hr_handoffs.prepare_handoff(
            session,
            user,
            category=category,
            summary=summary,
            conversation=[],
            platform=platform,
            platform_user_id=platform_user_id,
        )
    except hr_handoffs.HandoffError as exc:
        return {"error": str(exc)}
    command = "/confirm" if platform == "telegram" else "!confirm"
    return {
        "status": "awaiting_sender_confirmation",
        "summary": summary,
        "confirm_command": f"{command} {draft['code']}",
        "expires_in_minutes": draft["expires_in_minutes"],
        "note": note,
    }


# --- employee self-service ------------------------------------------------------------


async def _get_my_requests(session: AsyncSession, user: User) -> dict[str, Any]:
    today = _today()
    result: dict[str, Any] = {}
    submissions = (
        await session.scalars(
            select(VerificationItem)
            .where(
                VerificationItem.source == "chat",
                VerificationItem.requester_user_id == user.id,
                VerificationItem.status.in_(("open", "resolved", "rejected")),
            )
            .order_by(VerificationItem.created_at.desc())
            .limit(10)
        )
    ).all()
    result["leave_requests_sent"] = [
        {
            "target": "leave_submission",
            "id": str(item.id),
            "kind": (
                "xin hủy đơn đã duyệt"
                if item.reason_code == agent_actions.CANCEL_LEAVE_REASON_CODE
                else "xin nghỉ"
            ),
            "period": describe_period(
                date.fromisoformat(item.payload["start_date"]),
                date.fromisoformat(item.payload["end_date"]),
                item.payload["start_session"],
                item.payload["end_session"],
            ),
            "status": {"open": "Chờ HR xác minh", "resolved": "HR đã xử lý"}.get(
                item.status, "HR từ chối"
            ),
            "can_cancel": item.status == "open"
            and item.reason_code != agent_actions.CANCEL_LEAVE_REASON_CODE,
        }
        for item in submissions
    ]
    if user.employee_id:
        approved = (
            await session.scalars(
                select(LeaveRequest)
                .where(
                    LeaveRequest.employee_id == user.employee_id,
                    LeaveRequest.status == "approved",
                    LeaveRequest.end_date >= today,
                )
                .order_by(LeaveRequest.start_date)
                .limit(10)
            )
        ).all()
        result["approved_upcoming_leave"] = [
            {
                "target": "approved_leave",
                "id": str(row.id),
                "period": describe_period(
                    row.start_date, row.end_date, row.start_session, row.end_session
                ),
                "days": row.days,
            }
            for row in approved
        ]
        # A handled chat request whose leave is listed as approved would otherwise show twice.
        approved_periods = {item["period"] for item in result["approved_upcoming_leave"]}
        result["leave_requests_sent"] = [
            item
            for item in result["leave_requests_sent"]
            if not (item["status"] == "HR đã xử lý" and item["period"] in approved_periods)
        ]
        reports = (
            await session.scalars(
                select(AttendanceException)
                .where(
                    AttendanceException.employee_id == user.employee_id,
                    AttendanceException.status.in_(("logged", "acknowledged")),
                    AttendanceException.exception_date >= today - timedelta(days=31),
                )
                .order_by(AttendanceException.exception_date.desc())
                .limit(15)
            )
        ).all()
        result["attendance_reports"] = [
            {
                "target": "attendance",
                "id": str(row.id),
                "summary": attendance.describe(row),
                "status": attendance.STATUS_LABELS[row.status],
                "can_cancel": row.status == "logged",
            }
            for row in reports
        ]
    handoffs = (
        await session.scalars(
            select(HrHandoff)
            .where(
                HrHandoff.requester_user_id == user.id,
                HrHandoff.status.in_(("open", "in_progress", "resolved")),
            )
            .order_by(HrHandoff.created_at.desc())
            .limit(10)
        )
    ).all()
    result["hr_requests"] = [
        {
            "category": hr_handoffs.CATEGORY_LABELS.get(item.category, item.category),
            "summary": hr_handoffs.read_summary(item)[:200],
            "status": hr_handoffs.STATUS_LABELS.get(item.status, item.status),
        }
        for item in handoffs
    ]
    reminders = (
        await session.scalars(
            select(ChatOutbox)
            .where(
                ChatOutbox.user_id == user.id,
                ChatOutbox.source == "reminder",
                ChatOutbox.status == "scheduled",
            )
            .order_by(ChatOutbox.deliver_at)
            .limit(10)
        )
    ).all()
    zone = ZoneInfo(chat_outbox.local_zone())
    result["reminders"] = [
        {
            "target": "reminder",
            "id": str(row.id),
            "at": f"{row.deliver_at.astimezone(zone):%H:%M %d/%m/%Y}",
            "text": decrypt_field(row.text_enc, _field_key()).removeprefix("⏰ Nhắc việc: "),
        }
        for row in reminders
    ]
    result["note"] = "Chỉ dữ liệu của chính người gửi. Dùng target và id để hủy khi được yêu cầu."
    return result


def _field_key() -> str:
    from apps.core.app.config import get_settings

    return get_settings().field_encryption_key.get_secret_value()


async def _cancel_my_request(
    session: AsyncSession,
    user: User,
    args: dict[str, Any],
    platform: str | None,
    platform_user_id: int | None,
) -> dict[str, Any]:
    target = args["target"]
    permission = CANCEL_PERMISSIONS.get(target)
    if permission:
        decision = await authorize(session, user, permission, channel="agent_tool")
        if not decision.allowed:
            return {"error": "Bạn không có quyền hủy loại yêu cầu này qua trợ lý."}
    try:
        summary = await agent_actions.describe_cancel_target(
            session, user, target, args["id"], _today()
        )
        prepared = await agent_actions.prepare_action(
            session,
            user,
            "cancel_request",
            {"target": target, "id": args["id"]},
            summary,
            platform=platform,
            platform_user_id=platform_user_id,
        )
    except agent_actions.ActionError as exc:
        return {"error": str(exc)}
    return _confirmation(
        prepared,
        "Chưa hủy. Đọc lại summary và đưa nguyên văn lệnh xác nhận. Với đơn đã duyệt, HR "
        "mới là người quyết định hủy và hoàn phép.",
    )


async def _request_profile_update(
    session: AsyncSession, user: User, args: dict[str, Any], platform, platform_user_id
) -> dict[str, Any]:
    label = FIELD_LABELS[args["field"]]
    summary = f"Yêu cầu cập nhật {label}: {' '.join(args['new_value'].split())}"
    if args.get("note"):
        summary += f". Ghi chú: {' '.join(args['note'].split())}"
    return await _handoff_request(
        session,
        user,
        "personal_info",
        summary,
        platform,
        platform_user_id,
        "Chưa gửi HR. Nhắc người gửi kiểm tra thông tin mới và xác nhận mã. HR sẽ kiểm tra, "
        "có thể yêu cầu giấy tờ, rồi mới cập nhật hồ sơ.",
    )


async def _register_parking(
    session: AsyncSession, user: User, args: dict[str, Any], platform, platform_user_id
) -> dict[str, Any]:
    action = PARKING_ACTIONS[args.get("action") or "register"]
    parts = [
        f"{action} gửi xe tháng: {VEHICLE_LABELS[args['vehicle_type']]}",
        f"biển số {' '.join(args['license_plate'].split()).upper()}",
    ]
    if args.get("color"):
        parts.append(f"màu {args['color'].strip()}")
    if args.get("brand_model"):
        parts.append(args["brand_model"].strip())
    return await _handoff_request(
        session,
        user,
        "other",
        ", ".join(parts),
        platform,
        platform_user_id,
        "Chưa gửi HR. Đọc lại biển số cho người gửi kiểm tra rồi xác nhận mã. HR duyệt và "
        "báo kết quả; vé tháng áp dụng theo kỳ của công ty.",
    )


async def _request_hr_document(
    session: AsyncSession, user: User, args: dict[str, Any], platform, platform_user_id
) -> dict[str, Any]:
    summary = (
        f"Xin cấp {DOCUMENT_LABELS[args['document']].lower()}, {args.get('copies') or 1} bản. "
        f"Mục đích: {' '.join(args['purpose'].split())}"
    )
    if args.get("needed_by"):
        try:
            needed = date.fromisoformat(args["needed_by"])
            summary += f". Cần trước ngày {needed:%d/%m/%Y}"
        except ValueError:
            return {"error": "Ngày cần phải có dạng YYYY-MM-DD."}
    return await _handoff_request(
        session,
        user,
        "contract" if args["document"] == "contract_copy" else "other",
        summary,
        platform,
        platform_user_id,
        "Chưa gửi HR. Nhắc người gửi xác nhận mã. HR chuẩn bị, ký và báo khi có giấy; "
        "không hứa thời hạn.",
    )


async def _get_my_vehicles(session: AsyncSession, user: User) -> dict[str, Any]:
    if user.employee_id is None:
        return {"error": "Tài khoản chưa gắn với hồ sơ nhân viên."}
    rows = (
        await session.scalars(
            select(EmployeeVehicle).where(EmployeeVehicle.employee_id == user.employee_id)
        )
    ).all()
    return {
        "vehicles": [
            {
                "type": VEHICLE_LABELS.get(row.vehicle_type, row.vehicle_type),
                "license_plate": row.license_plate_masked,
                "color": row.color,
                "brand_model": row.brand_model,
                "monthly_parking": row.monthly_parking_enrolled,
                "active": row.is_active,
            }
            for row in rows
        ],
        "note": "Muốn đăng ký hoặc đổi xe thì dùng register_parking.",
    }


async def _count_working_days(session: AsyncSession, args: dict[str, Any]) -> dict[str, Any]:
    try:
        start = date.fromisoformat(args["start_date"])
        end = date.fromisoformat(args["end_date"])
    except ValueError:
        return {"error": "Ngày phải có dạng YYYY-MM-DD."}
    if end < start or (end - start).days > 366:
        return {"error": "Khoảng ngày không hợp lệ."}
    calendar = await get_leave_calendar_config(session)
    weekdays = set(calendar["working_days"])
    holidays = {date.fromisoformat(d) for d in calendar["holidays"]}
    days = count_workdays(
        start,
        end,
        args.get("start_session") or "full",
        args.get("end_session") or "full",
        weekdays,
        holidays,
    )
    skipped = []
    counted = []
    current = start
    while current <= end:
        label = f"{WEEKDAYS[current.weekday()]} {current:%d/%m}"
        if current in holidays:
            skipped.append(f"{label} (ngày lễ)")
        elif current.weekday() not in weekdays:
            skipped.append(label)
        else:
            counted.append(label)
        current += timedelta(days=1)
    result = {
        "working_days": days,
        "period": describe_period(
            start, end, args.get("start_session") or "full", args.get("end_session") or "full"
        ),
        "counted": counted[:40],
        "not_counted": skipped[:40],
        "note": (
            "Theo lịch làm việc và ngày lễ HR đã cấu hình; số phép thực trừ do HR chốt. Chỉ nêu "
            "đúng các ngày trong counted/not_counted, không tự suy thêm. Nếu người gửi đang xin "
            "nghỉ (không chỉ hỏi số ngày), gọi submit_leave_request với khoảng này ngay."
        ),
    }
    unset_years = sorted(
        {start.year, end.year} - {holiday.year for holiday in holidays}
    )
    if unset_years:
        result["holidays_missing_for_years"] = unset_years
        result["holiday_note"] = (
            f"HR chưa nhập ngày lễ của năm {', '.join(map(str, unset_years))}, nên ngày lễ "
            "trong khoảng này (nếu có) đang bị tính như ngày làm việc. Nói rõ điều này với "
            "người gửi."
        )
    return result


async def _schedule_reminder(
    session: AsyncSession, user: User, args: dict[str, Any], platform: str | None
) -> dict[str, Any]:
    try:
        row = await chat_outbox.schedule_reminder(
            session, user, args["text"], args["remind_at"], channel=f"{platform}_gateway"
        )
    except chat_outbox.OutboxError as exc:
        return {"error": str(exc)}
    zone = ZoneInfo(chat_outbox.local_zone())
    return {
        "status": "scheduled",
        "id": str(row.id),
        "at": f"{row.deliver_at.astimezone(zone):%H:%M %d/%m/%Y}",
        "note": "Đã hẹn. Lời nhắc gửi qua chat riêng; hủy được bằng cancel_my_request.",
    }


# --- HR work --------------------------------------------------------------------------


async def _list_recurring_tasks(session: AsyncSession, args: dict[str, Any]) -> dict[str, Any]:
    try:
        first = _parse_date(args.get("date"), _today())
    except ValueError as exc:
        return {"error": str(exc)}
    days = args.get("days") or 1
    tasks = (
        await session.scalars(
            select(RecurringTask).where(RecurringTask.active.is_(True)).order_by(RecurringTask.title)
        )
    ).all()
    last = first + timedelta(days=days - 1)
    done = {
        (row.task_id, row.occurrence): row
        for row in (
            await session.scalars(
                select(RecurringTaskCompletion).where(
                    RecurringTaskCompletion.occurrence >= first,
                    RecurringTaskCompletion.occurrence <= last,
                )
            )
        ).all()
    }
    items = []
    for offset in range(days):
        day = first + timedelta(days=offset)
        for task in tasks:
            if task.frequency == "daily" and days > 1:
                continue
            if occurs_on(task, day):
                completion = done.get((task.id, day))
                items.append(
                    {
                        "task_id": str(task.id),
                        "occurrence": day.isoformat(),
                        "when": f"{WEEKDAYS[day.weekday()]} {day:%d/%m}",
                        "title": task.title,
                        "rule": describe_rule(task),
                        "done": completion is not None,
                        "done_note": completion.note if completion else None,
                    }
                )
    return {
        "from": first.isoformat(),
        "to": last.isoformat(),
        "tasks": items[:80],
        "note": "Việc hằng ngày chỉ liệt kê khi xem một ngày.",
    }


async def _mark_recurring_task_done(
    session: AsyncSession, user: User, args: dict[str, Any], platform: str | None
) -> dict[str, Any]:
    try:
        task_id = uuid.UUID(args["task_id"])
        occurrence = date.fromisoformat(args["occurrence"])
    except ValueError:
        return {"error": "task_id hoặc ngày không hợp lệ."}
    task = await session.get(RecurringTask, task_id)
    if task is None or not task.active:
        return {"error": "Không tìm thấy việc định kỳ này."}
    if not occurs_on(task, occurrence):
        return {"error": "Việc này không đến hạn vào ngày đó."}
    if abs((occurrence - _today()).days) > 31:
        return {"error": "Chỉ đánh dấu được trong vòng 31 ngày."}
    existing = await session.scalar(
        select(RecurringTaskCompletion).where(
            RecurringTaskCompletion.task_id == task_id,
            RecurringTaskCompletion.occurrence == occurrence,
        )
    )
    done = args.get("done", True)
    if done and existing is None:
        session.add(
            RecurringTaskCompletion(
                task_id=task_id,
                occurrence=occurrence,
                done_by=user.id,
                note=" ".join((args.get("note") or "").split())[:300] or None,
            )
        )
    elif not done and existing is not None:
        await session.delete(existing)
    await append_audit(
        session,
        actor_user_id=user.id,
        action="recurring_task_marked",
        object_type="recurring_task",
        object_id=str(task_id),
        metadata={"occurrence": occurrence.isoformat(), "done": bool(done)},
        ip_or_channel=f"{platform or 'agent'}_gateway",
    )
    return {"task": task.title, "occurrence": occurrence.isoformat(), "done": bool(done)}


async def _allowed(session: AsyncSession, user: User, permission: str) -> str | None:
    decision = await authorize(session, user, permission, channel="agent_tool")
    return (decision.effective_scope or "none") if decision.allowed else None


def _in_scope(query, scope: str, user: User):
    if scope == "all":
        return query
    if scope == "department":
        return query.where(
            Employee.department_id.in_(
                select(UserScopeDepartment.department_id).where(
                    UserScopeDepartment.user_id == user.id
                )
            )
        )
    if scope == "self":
        return query.where(Employee.id == user.employee_id)
    return query.where(Employee.id.is_(None))


async def _list_pending_work(session: AsyncSession, user: User) -> dict[str, Any]:
    today = _today()
    result: dict[str, Any] = {}
    items = (
        await session.scalars(
            select(VerificationItem)
            .where(VerificationItem.status == "open")
            .order_by(VerificationItem.created_at)
            .limit(50)
        )
    ).all()
    result["leave_verification"] = {
        "open": len(items),
        "items": [
            {
                "source": "chat" if item.source == "chat" else "email",
                "reason": item.reason_code,
                "employee_code": item.payload.get("employee_code"),
                "start_date": item.payload.get("start_date"),
                "end_date": item.payload.get("end_date"),
                "waiting_since": f"{item.created_at:%d/%m}",
            }
            for item in items[:10]
        ],
    }
    if await _allowed(session, user, hr_handoffs.MANAGE_PERMISSION):
        handoffs = (
            await session.scalars(
                select(HrHandoff)
                .where(HrHandoff.status.in_(("open", "in_progress")))
                .order_by(HrHandoff.confirmed_at)
                .limit(50)
            )
        ).all()
        visible = [h for h in handoffs if await hr_handoffs.can_manage(session, user, h)]
        result["hr_handoffs"] = {
            "open": len(visible),
            "items": [
                {
                    "handoff_id": str(h.id),
                    "category": hr_handoffs.CATEGORY_LABELS.get(h.category, h.category),
                    "summary": hr_handoffs.read_summary(h)[:300],
                    "status": hr_handoffs.STATUS_LABELS.get(h.status, h.status),
                    "since": f"{(h.confirmed_at or h.created_at):%d/%m %H:%M}",
                }
                for h in visible[:10]
            ],
        }
    if await _allowed(session, user, attendance.MANAGE_PERMISSION):
        query, _scope = await attendance.scoped_query(
            session, user, attendance.MANAGE_PERMISSION, channel="agent_tool"
        )
        rows = (
            await session.execute(query.where(AttendanceException.status == "logged").limit(200))
        ).all()
        result["attendance_unreviewed"] = len(rows)
    scope = await _allowed(session, user, "hr.contract.read")
    if scope and scope != "self":
        query = _in_scope(
            select(EmployeeContract, Employee)
            .join(Employee, Employee.id == EmployeeContract.employee_id)
            .where(
                EmployeeContract.status == "active",
                EmployeeContract.end_date.is_not(None),
                EmployeeContract.end_date >= today,
                EmployeeContract.end_date <= today + timedelta(days=30),
            )
            .order_by(EmployeeContract.end_date),
            scope,
            user,
        )
        contracts = (await session.execute(query.limit(20))).all()
        result["contracts_expiring_30d"] = [
            {"employee_code": emp.employee_code, "end_date": f"{c.end_date:%d/%m/%Y}"}
            for c, emp in contracts
        ]
    result["note"] = (
        "Trợ lý không duyệt đơn nghỉ; HR duyệt trên Dashboard. Có thể trả lời yêu cầu chuyển "
        "HR bằng reply_hr_handoff."
    )
    return result


async def _hr_monthly_summary(
    session: AsyncSession, user: User, args: dict[str, Any]
) -> dict[str, Any]:
    month = args.get("month") or _today().strftime("%Y-%m")
    try:
        first, following = attendance.month_bounds(month)
        query, _scope = await attendance.scoped_query(
            session, user, attendance.READ_PERMISSION, channel="agent_tool"
        )
    except (ValueError, PermissionError):
        return {"error": "Tháng không hợp lệ hoặc bạn không có quyền xem."}
    rows = (
        await session.execute(
            query.where(
                AttendanceException.exception_date >= first,
                AttendanceException.exception_date < following,
                AttendanceException.status.in_(("logged", "acknowledged")),
            )
        )
    ).all()
    by_type: Counter[str] = Counter()
    by_employee: Counter[str] = Counter()
    late_minutes = 0
    for item, employee in rows:
        by_type[attendance.TYPE_LABELS[item.exception_type]] += 1
        by_employee[employee.employee_code] += 1
        if item.exception_type == "late":
            late_minutes += item.minutes or 0
    result: dict[str, Any] = {
        "month": month,
        "attendance_by_type": dict(by_type),
        "late_minutes_total": late_minutes,
        "attendance_top_employees": by_employee.most_common(10),
        "attendance_note": "Chỉ gồm bản nhân viên tự báo, chưa phải dữ liệu máy chấm công.",
    }
    scope = await _allowed(session, user, "hr.leave.read")
    if scope:
        leave_query = _in_scope(
            select(LeaveRequest, Employee)
            .join(Employee, Employee.id == LeaveRequest.employee_id)
            .where(
                LeaveRequest.status == "approved",
                LeaveRequest.start_date < following,
                LeaveRequest.end_date >= first,
            ),
            scope,
            user,
        )
        leaves = (await session.execute(leave_query)).all()
        result["approved_leave_requests"] = len(leaves)
        result["approved_leave_days"] = round(sum(row.days for row, _ in leaves), 1)
    return result


async def _reply_hr_handoff(
    session: AsyncSession, user: User, args: dict[str, Any], platform, platform_user_id
) -> dict[str, Any]:
    try:
        summary = await agent_actions.describe_handoff_reply(
            session, user, args["handoff_id"], args["reply"]
        )
        prepared = await agent_actions.prepare_action(
            session,
            user,
            "handoff_reply",
            {"handoff_id": args["handoff_id"], "reply": " ".join(args["reply"].split())},
            summary,
            platform=platform,
            platform_user_id=platform_user_id,
        )
    except agent_actions.ActionError as exc:
        return {"error": str(exc)}
    return _confirmation(
        prepared,
        "Chưa gửi. Đọc lại câu trả lời cho HR kiểm tra rồi đưa nguyên văn lệnh xác nhận.",
    )


async def _send_announcement(
    session: AsyncSession, user: User, args: dict[str, Any], platform, platform_user_id
) -> dict[str, Any]:
    department_id = None
    label = "toàn bộ nhân viên trong phạm vi"
    name = " ".join((args.get("department_name") or "").split())
    if name:
        department = await session.scalar(
            select(Department).where(func.lower(Department.name) == name.lower())
        )
        if department is None:
            return {"error": "Không tìm thấy phòng ban với tên này."}
        department_id = str(department.id)
        label = f"phòng {department.name}"
    text = (args.get("text") or "").strip()[: agent_actions.MAX_ANNOUNCEMENT_CHARS]
    group = " ".join((args.get("employee_group") or "").split())[:60] or None
    if group:
        label += f", nhóm '{group}'"
    try:
        recipients = await agent_actions.announcement_recipients(
            session, user, department_id, group
        )
        prepared = await agent_actions.prepare_action(
            session,
            user,
            "announcement",
            {"department_id": department_id, "group": group, "text": text},
            f"Gửi thông báo tới {label} ({len(recipients)} người đã liên kết chat): {text}",
            platform=platform,
            platform_user_id=platform_user_id,
        )
    except agent_actions.ActionError as exc:
        return {"error": str(exc)}
    return _confirmation(
        prepared,
        "Chưa gửi. Đọc lại nội dung và số người nhận cho HR kiểm tra rồi đưa nguyên văn lệnh "
        "xác nhận.",
    )


async def _list_document_templates(session: AsyncSession, user: User) -> dict[str, Any]:
    templates = await hr_documents.usable_templates(session, user)
    if not templates:
        return {
            "templates": [],
            "note": "Chưa có mẫu giấy tờ nào bạn được soạn. Có thể nhờ HR qua request_hr_document.",
        }
    return {
        "templates": [
            {
                "template_code": row.code,
                "name": row.name,
                "description": row.description or "",
                "for": "chính người gửi" if row.audience == "self" else "HR soạn cho nhân viên",
                "fields_to_ask": {
                    name: hr_documents.field_label(row, name)
                    for name in hr_documents.requester_fields(row)
                },
            }
            for row in templates
        ],
        "note": "Các trường hồ sơ (họ tên, chức vụ, phòng ban, ngày lập) được điền tự động.",
        "next_step": (
            "Nếu tin nhắn của người gửi đã có đủ fields_to_ask của mẫu phù hợp, gọi "
            "draft_document ngay bây giờ với các giá trị đó; chỉ hỏi lại trường còn thiếu."
        ),
    }


async def _draft_document(
    session: AsyncSession, user: User, args: dict[str, Any], platform, platform_user_id
) -> dict[str, Any]:
    code = (args.get("employee_code") or "").strip()
    if code:
        employee = await session.scalar(
            select(Employee).where(func.upper(Employee.employee_code) == code.upper())
        )
    else:
        employee = await session.get(Employee, user.employee_id) if user.employee_id else None
    if employee is None:
        return {"error": "Không tìm thấy hồ sơ nhân viên cần soạn giấy tờ."}
    try:
        template = await hr_documents.resolve_template(session, args.get("template_code") or "")
        fields = await hr_documents.check_request(
            session, user, template, employee, dict(args.get("fields") or {})
        )
    except hr_documents.DocumentError as exc:
        return {"error": str(exc), "next_step": "Hỏi người gửi phần còn thiếu rồi gọi lại."}
    details = "; ".join(
        f"{hr_documents.field_label(template, name)}: {value}" for name, value in fields.items()
    )
    summary = f"Soạn {template.name} cho {employee.employee_code}" + (
        f". {details}" if details else ""
    )
    try:
        prepared = await agent_actions.prepare_action(
            session,
            user,
            "document",
            {
                "template_id": str(template.id),
                "template_sha256": template.sha256,
                "employee_id": str(employee.id),
                "fields": fields,
            },
            summary,
            platform=platform,
            platform_user_id=platform_user_id,
        )
    except agent_actions.ActionError as exc:
        return {"error": str(exc)}
    result = _confirmation(
        prepared,
        "Chưa tạo file. Chỉ báo tên mẫu và các thông tin trong 'filled_fields' để người gửi "
        "kiểm tra; KHÔNG tự viết lại nội dung giấy (file dùng đúng câu chữ của mẫu công ty). "
        "Đưa nguyên văn lệnh xác nhận. Sau khi xác nhận, file Word/PDF được gửi vào chính cuộc "
        "trò chuyện này (không tự gửi cho HR); người gửi kiểm tra, ký và nộp theo quy trình.",
    )
    result["template"] = template.name
    result["filled_fields"] = {
        hr_documents.field_label(template, name): value for name, value in fields.items()
    }
    result["profile_fields_auto"] = [
        hr_documents.field_label(template, name)
        for name in template.required_placeholders or []
        if name in hr_documents.AUTO_FIELD_LABELS
    ]
    return result


async def _department_by_name(session: AsyncSession, name: str) -> Department | None:
    return await session.scalar(
        select(Department).where(func.lower(Department.name) == name.lower())
    )


async def _announce_company_event(
    session: AsyncSession, user: User, args: dict[str, Any], platform, platform_user_id
) -> dict[str, Any]:
    name = " ".join((args.get("department_name") or "").split())
    department = None
    if name:
        department = await _department_by_name(session, name)
        if department is None:
            return {"error": "Không tìm thấy phòng ban với tên này."}
    try:
        data = company_events.clean_event(
            {**args, "department_id": str(department.id) if department else None}, _today()
        )
        if department is not None and data["is_day_off"]:
            return {"error": "Ngày nghỉ của cả công ty không gắn với một phòng ban."}
        count = 0
        if data["notify"]:
            count = len(
                await agent_actions.announcement_recipients(
                    session, user, data["department_id"]
                )
            )
        start = date.fromisoformat(data["start_date"])
        end = date.fromisoformat(data["end_date"])
        summary = (
            f"{company_events.KIND_LABELS[data['kind']]}: {data['title']}, "
            f"{company_events.describe_dates(start, end)}"
            + (" (nghỉ, không tính ngày công)" if data["is_day_off"] else "")
            + (f"; gửi cho {count} người" if count else "; chỉ lưu, không gửi tin")
            + (f" thuộc phòng {department.name}" if department and count else "")
        )
        prepared = await agent_actions.prepare_action(
            session,
            user,
            "company_event",
            data,
            summary,
            platform=platform,
            platform_user_id=platform_user_id,
        )
    except (company_events.EventError, agent_actions.ActionError) as exc:
        return {"error": str(exc)}
    return _confirmation(
        prepared,
        "Chưa lưu, chưa gửi. Đọc lại tiêu đề, ngày (kèm thứ) và số người nhận cho HR kiểm tra "
        "rồi đưa nguyên văn lệnh xác nhận.",
    )


async def _list_company_events(
    session: AsyncSession, user: User, args: dict[str, Any]
) -> dict[str, Any]:
    today = _today()
    try:
        start = _parse_date(args.get("from_date"), today - timedelta(days=30))
        end = _parse_date(args.get("to_date"), today + timedelta(days=183))
    except ValueError as exc:
        return {"error": str(exc)}
    if end < start or (end - start).days > 800:
        return {"error": "Khoảng ngày không hợp lệ (tối đa khoảng 2 năm)."}
    events = await company_events.visible_events(
        session, user, start, end, args.get("keyword")
    )
    names = await company_events.department_names(
        session, {e.department_id for e in events if e.department_id}
    )
    return {
        "from": f"{start:%d/%m/%Y}",
        "to": f"{end:%d/%m/%Y}",
        "events": [
            {
                "title": e.title,
                "type": company_events.KIND_LABELS.get(e.kind, e.kind),
                "dates": company_events.describe_dates(e.start_date, e.end_date),
                "weekday_start": WEEKDAYS[e.start_date.weekday()],
                "day_off": e.is_day_off,
                "for": names.get(e.department_id, "Phòng ban")
                if e.department_id
                else "Toàn công ty",
                "details": (e.details or "")[:600],
                "past": e.end_date < today,
            }
            for e in events
        ],
        "note": "Chỉ gồm những gì HR đã đăng qua trợ lý hoặc Dashboard; chưa có thì nói chưa có "
        "thông tin, không tự suy ra lịch nghỉ.",
    }


_CELL = re.compile(r"^[A-Za-z]{1,3}[1-9][0-9]{0,6}$")
_BAD_NAME = re.compile(r'[<>:"/\\|?*]')


def _file_name(raw: str) -> str:
    return PureWindowsPath(str(raw)).name or str(raw)


def _output_name(raw: str, suffix: str) -> str:
    name = (raw or "").strip()
    if (
        not name.casefold().endswith(suffix)
        or _BAD_NAME.search(name)
        or name.startswith(".")
        or len(name) > 120
    ):
        raise ValueError(f"Tên file kết quả phải là tên file đơn giản, đuôi {suffix}.")
    return name


async def _prepare_desktop(
    session: AsyncSession,
    user: User,
    kind: str,
    payload: dict[str, Any],
    summary: str,
    note: str,
    platform: str | None,
    platform_user_id: int | None,
) -> dict[str, Any]:
    if kind in {"xlsx_edit", "pdf_transform"}:
        decision = await authorize(session, user, "desktop.office.process", channel="agent_tool")
        if not decision.allowed:
            return {"error": "Bạn không có quyền xử lý file Office/PDF."}
    try:
        prepared = await agent_actions.prepare_action(
            session,
            user,
            kind,
            payload,
            summary,
            platform=platform,
            platform_user_id=platform_user_id,
        )
    except agent_actions.ActionError as exc:
        return {"error": str(exc)}
    return _confirmation(prepared, note)


_ROW_LINE = re.compile(r"^Dòng (\d+): (.*)$")
_CELL_PART = re.compile(r"^([A-Z]{1,3})=(.*)$", re.S)


async def _spreadsheet_rows(source_path: str) -> dict[str, dict[int, dict[str, str]]] | None:
    """Sheet -> row -> column -> value, read through the Desktop Agent; None if unreadable."""
    try:
        data = await desktop_client.desktop_call(
            "/office/read", {"path": source_path, "max_chars": 20000}, timeout=30
        )
    except desktop_client.DesktopError:
        return None
    content = str((data or {}).get("content") or "")
    sheets: dict[str, dict[int, dict[str, str]]] = {}
    current: dict[int, dict[str, str]] | None = None
    for line in content.splitlines():
        if line.startswith("[Sheet: ") and line.endswith("]"):
            current = sheets.setdefault(line[len("[Sheet: ") : -1], {})
            continue
        match = _ROW_LINE.match(line)
        if current is None or match is None:
            continue
        cells: dict[str, str] = {}
        for part in match.group(2).split(" | "):
            cell = _CELL_PART.match(part)
            if cell:
                cells[cell.group(1)] = cell.group(2)
        current[int(match.group(1))] = cells
    return sheets or None


def _describe_cell_edit(
    edit: dict[str, Any], sheets: dict[str, dict[int, dict[str, str]]] | None
) -> str:
    """'T12!F3 (dòng 3: DEMO-02 · Lê Văn Thử; hiện: trống) → value', so the row can be checked."""
    target = f"{edit['sheet']}!{edit['cell']}"
    new_value = "(xóa trống)" if edit["value"] in (None, "") else str(edit["value"])
    if sheets is None:
        return f"{target} → {new_value}"
    match = re.fullmatch(r"([A-Z]{1,3})(\d+)", edit["cell"])
    if match is None:
        return f"{target} → {new_value}"
    column, row = match.group(1), int(match.group(2))
    cells = sheets.get(edit["sheet"], {}).get(row, {})
    label = " · ".join(
        value[:40] for key, value in sorted(cells.items(), key=lambda kv: (len(kv[0]), kv[0]))
        if key != column
    )
    label = " · ".join(label.split(" · ")[:2]) if label else "dòng trống"
    current = cells.get(column)
    now = f"hiện: {current[:40]}" if current else "hiện đang trống"
    return f"{target} (dòng {row}: {label}; {now}) → {new_value}"


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text.replace("đ", "d").replace("Đ", "D"))
    plain = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(plain.casefold().split())


def _number(text: Any) -> float | None:
    try:
        return float(str(text).strip().replace(",", "."))
    except ValueError:
        return None


def _column_letter(rows: dict[int, dict[str, str]], column: str) -> str:
    """A column given as its letter or as its header text in the first row."""
    wanted = column.strip()
    if re.fullmatch(r"[A-Za-z]{1,3}", wanted):
        return wanted.upper()
    if rows:
        header = rows[min(rows)]
        for letter, title in header.items():
            if _fold(title) == _fold(wanted):
                return letter
    raise ValueError(f"Không thấy cột '{column}' trong dòng tiêu đề.")


def _matches(cell: str | None, op: str, target: Any) -> bool:
    if op in {"gt", "gte", "lt", "lte"}:
        left, right = _number(cell), _number(target)
        if left is None or right is None:
            return False
        return {
            "gt": left > right,
            "gte": left >= right,
            "lt": left < right,
            "lte": left <= right,
        }[op]
    left_num, right_num = _number(cell), _number(target)
    if op in {"eq", "ne"} and left_num is not None and right_num is not None:
        equal = left_num == right_num
    else:
        equal = _fold(cell or "") == _fold(str(target))
    if op == "eq":
        return equal
    if op == "ne":
        return not equal
    return _fold(str(target)) in _fold(cell or "")


def _cells_where(
    sheets: dict[str, dict[int, dict[str, str]]], sheet: str, edit: dict[str, Any]
) -> list[str]:
    """The cells of one column on every data row that meets the condition, found by code."""
    rows = sheets.get(sheet)
    if rows is None:
        raise ValueError(f"File không có sheet {sheet}.")
    where = edit.get("where")
    if not isinstance(where, dict):
        raise ValueError("Mỗi mục cần cell, hoặc column kèm where để chọn dòng.")
    if not edit.get("column"):
        raise ValueError(
            "Thiếu column: cột sẽ được ghi giá trị (chữ cột như 'F' hoặc tên tiêu đề như "
            "'Ghi chú'); where chỉ dùng để chọn dòng."
        )
    target = _column_letter(rows, str(edit["column"]))
    key = _column_letter(rows, str(where.get("column", "")))
    header_row = min(rows) if rows else 0
    found = [
        f"{target}{row}"
        for row, cells in sorted(rows.items())
        if row != header_row and _matches(cells.get(key), str(where.get("op")), where.get("value"))
    ]
    if not found:
        raise ValueError("Không có dòng nào thỏa điều kiện; kiểm tra lại cột và giá trị.")
    return found


async def _edit_spreadsheet(
    session: AsyncSession, user: User, args: dict[str, Any], platform, platform_user_id
) -> dict[str, Any]:
    try:
        output = _output_name(args.get("output_name", ""), ".xlsx")
    except ValueError as exc:
        return {"error": str(exc)}
    requested = list(args.get("edits") or [])
    for edit in requested:
        value = edit.get("value")
        if isinstance(value, str) and value.lstrip().startswith("="):
            return {"error": "Không nhập công thức mới vào Excel; chỉ ghi giá trị."}
    needs_rows = any(not edit.get("cell") for edit in requested)
    sheets = await _spreadsheet_rows(args["source_path"])
    if needs_rows and sheets is None:
        return {"error": "Chưa đọc được file Excel để tìm dòng cần sửa."}
    edits: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for edit in requested:
        sheet = str(edit.get("sheet", "")).strip()
        value = edit.get("value")
        if edit.get("cell") and edit.get("where"):
            return {
                "error": "Mỗi mục chỉ dùng một cách: cell (ô cụ thể) hoặc column + where "
                "(chọn dòng theo điều kiện), không dùng cả hai."
            }
        if edit.get("cell"):
            cells = [str(edit["cell"]).upper()]
        else:
            try:
                cells = _cells_where(sheets or {}, sheet, edit)
            except ValueError as exc:
                return {"error": str(exc), "sheets": sorted(sheets or {})[:20]}
        for cell in cells:
            if not _CELL.fullmatch(cell) or not sheet:
                return {"error": f"Ô không hợp lệ: {sheet}!{cell}"}
            if (sheet, cell) in seen:
                return {"error": f"Ô {sheet}!{cell} bị sửa hai lần."}
            seen.add((sheet, cell))
            edits.append({"sheet": sheet, "cell": cell, "value": value})
    if not edits:
        return {"error": "Chưa có ô nào cần sửa."}
    if len(edits) > 50:
        return {"error": "Một lần chỉ sửa tối đa 50 ô; hãy thu hẹp điều kiện."}
    payload = {"source_path": args["source_path"], "output_name": output, "edits": edits}
    if sheets is not None:
        missing = sorted({e["sheet"] for e in edits} - set(sheets))
        if missing:
            return {
                "error": f"File không có sheet {', '.join(missing)}.",
                "sheets": sorted(sheets)[:20],
            }
    shown = "; ".join(_describe_cell_edit(e, sheets) for e in edits[:10])
    more = f" (và {len(edits) - 10} ô khác)" if len(edits) > 10 else ""
    return await _prepare_desktop(
        session,
        user,
        "xlsx_edit",
        payload,
        f"Sửa {len(edits)} ô trong {_file_name(args['source_path'])} → file mới {output}: "
        f"{shown}{more}",
        "Chưa sửa gì. Chép nguyên phần summary (mỗi ô kèm dòng của ai và giá trị hiện tại) để "
        "người gửi kiểm tra đúng dòng, đưa nguyên văn lệnh xác nhận; sau khi xác nhận hệ thống "
        "tạo file mới trong thư mục HR_AI/workspace, file gốc giữ nguyên. Không nói là đã sửa "
        "trước khi người gửi xác nhận. Nếu dòng trong summary không phải dòng người gửi "
        "muốn sửa thì soạn lại với đúng ô.",
        platform,
        platform_user_id,
    )


async def _transform_pdf(
    session: AsyncSession, user: User, args: dict[str, Any], platform, platform_user_id
) -> dict[str, Any]:
    try:
        output = _output_name(args.get("output_name", ""), ".pdf")
    except ValueError as exc:
        return {"error": str(exc)}
    operation = args["operation"]
    pages = [int(p) for p in args.get("pages") or []]
    rotation = args.get("rotation")
    if operation == "rotate" and rotation is None:
        return {"error": "Cần biết xoay bao nhiêu độ (90, 180 hoặc 270)."}
    if operation == "extract_pages" and not pages:
        return {"error": "Cần biết lấy những trang nào."}
    if operation == "merge" and len(args["input_paths"]) < 2:
        return {"error": "Ghép PDF cần ít nhất hai file."}
    payload = {
        "operation": operation,
        "input_paths": list(args["input_paths"]),
        "output_name": output,
        "pages": pages if operation == "extract_pages" else [],
        "rotation": rotation if operation == "rotate" else None,
    }
    label = {
        "merge": f"Ghép {len(payload['input_paths'])} file PDF",
        "rotate": f"Xoay {rotation}° file PDF",
        "extract_pages": f"Lấy trang {', '.join(map(str, pages[:20]))} của file PDF",
    }[operation]
    return await _prepare_desktop(
        session,
        user,
        "pdf_transform",
        payload,
        f"{label} → file mới {output}",
        "Chưa xử lý, không nói là đã làm. Sau khi xác nhận, file mới nằm trong thư mục "
        "HR_AI/workspace (không phải thư mục của file gốc). Nêu thao tác và tên file kết quả, "
        "đưa nguyên văn lệnh xác nhận; file gốc "
        "giữ nguyên.",
        platform,
        platform_user_id,
    )


async def _list_printers() -> dict[str, Any]:
    try:
        result = await desktop_client.desktop_call("/print/printers", timeout=20)
    except desktop_client.DesktopError as exc:
        return {"error": str(exc)}
    printers = list(result.get("printers") or [])
    return {"printers": printers, "count": len(printers)}


async def _print_document(
    session: AsyncSession, user: User, args: dict[str, Any], platform, platform_user_id
) -> dict[str, Any]:
    copies = int(args.get("copies") or 1)
    path = str(args["path"])
    if path.casefold().endswith(".docx"):
        # A drafted document is saved as DOCX and PDF; print the PDF so the layout is fixed.
        sibling = path[: -len(".docx")] + ".pdf"
        try:
            await desktop_client.desktop_call("/print/inspect", {"path": sibling}, timeout=30)
            path = sibling
        except desktop_client.DesktopError:
            pass
    args = {**args, "path": path}
    try:
        inspected = await desktop_client.desktop_call(
            "/print/inspect", {"path": args["path"]}, timeout=30
        )
        printers = list(
            (await desktop_client.desktop_call("/print/printers", timeout=20)).get("printers")
            or []
        )
    except desktop_client.DesktopError as exc:
        return {"error": str(exc)}
    digest = str(inspected.get("sha256", ""))
    if not re.fullmatch(r"[a-f0-9]{64}", digest):
        return {"error": "Không kiểm tra được file cần in."}
    printer = (args.get("printer_name") or "").strip()
    if not printers:
        return {"error": "Máy HR chưa kết nối máy in nào."}
    if not printer:
        if len(printers) > 1:
            return {
                "needs_printer": True,
                "printers": printers,
                "next_step": "Hỏi người gửi muốn in ở máy nào rồi gọi lại với printer_name.",
            }
        printer = printers[0]
    if printer not in printers:
        return {"error": f"Không có máy in '{printer}'.", "printers": printers}
    payload = {
        "path": args["path"],
        "printer_name": printer,
        "copies": copies,
        "expected_sha256": digest,
    }
    return await _prepare_desktop(
        session,
        user,
        "print_file",
        payload,
        f"In {copies} bản {inspected.get('name') or _file_name(args['path'])} tại máy in {printer}",
        "Chưa in, không nói là đã in. Mỗi yêu cầu in chỉ tạo một lệnh in (bản PDF), không gọi "
        "lại cho bản DOCX cùng tên. Nêu tên file, máy in, số bản và đưa nguyên văn lệnh xác "
        "nhận. Nếu file bị sửa sau bước này, lệnh in sẽ bị từ chối.",
        platform,
        platform_user_id,
    )


async def _get_usage_help(
    session: AsyncSession, user: User, args: dict[str, Any]
) -> dict[str, Any]:
    granted = set(await effective_permissions(session, user))
    found = usage_help.search(str(args.get("question") or ""), granted)
    leave = await get_leave_chat_config(session)
    found["current_settings"] = {
        "assistant_name": get_settings().assistant_name,
        "leave_in_chat": (
            "soạn email để nhân viên tự gửi HCNS"
            if leave["mode"] == "email_guide"
            else "gửi yêu cầu vào hàng chờ HR sau khi nhân viên xác nhận mã"
        ),
        "leave_email_to": leave["email_to"] or None,
    }
    found["note"] = (
        "Trả lời ngắn gọn theo đúng các mục hướng dẫn và current_settings, giữ nguyên tên "
        "menu, nút, lệnh. Hướng dẫn chỉ gồm phần người hỏi được dùng; nếu không có mục phù "
        "hợp thì nói chưa có hướng dẫn cho việc đó (có thể gợi ý từ topics) và đề nghị liên "
        "hệ Phòng HCNS hoặc quản trị viên. Không bịa menu, lệnh hay cấu hình không có trong "
        "hướng dẫn; không đưa giá trị bí mật."
    )
    return found


async def execute_action_tool(
    session: AsyncSession,
    user: User,
    name: str,
    args: dict[str, Any],
    *,
    platform: str | None,
    platform_user_id: int | None,
) -> dict[str, Any]:
    decision = await authorize(
        session, user, ACTION_TOOL_PERMISSIONS[name], channel="agent_tool"
    )
    if not decision.allowed:
        return {"error": "Bạn không có quyền dùng chức năng này."}
    if name == GET_MY_REQUESTS.name:
        return await _get_my_requests(session, user)
    if name == CANCEL_MY_REQUEST.name:
        return await _cancel_my_request(session, user, args, platform, platform_user_id)
    if name == REQUEST_PROFILE_UPDATE.name:
        return await _request_profile_update(session, user, args, platform, platform_user_id)
    if name == REGISTER_PARKING.name:
        return await _register_parking(session, user, args, platform, platform_user_id)
    if name == REQUEST_HR_DOCUMENT.name:
        return await _request_hr_document(session, user, args, platform, platform_user_id)
    if name == GET_MY_VEHICLES.name:
        return await _get_my_vehicles(session, user)
    if name == COUNT_WORKING_DAYS.name:
        return await _count_working_days(session, args)
    if name == SCHEDULE_REMINDER.name:
        return await _schedule_reminder(session, user, args, platform)
    if name == LIST_RECURRING_TASKS.name:
        return await _list_recurring_tasks(session, args)
    if name == MARK_RECURRING_TASK_DONE.name:
        return await _mark_recurring_task_done(session, user, args, platform)
    if name == LIST_PENDING_WORK.name:
        return await _list_pending_work(session, user)
    if name == HR_MONTHLY_SUMMARY.name:
        return await _hr_monthly_summary(session, user, args)
    if name == REPLY_HR_HANDOFF.name:
        return await _reply_hr_handoff(session, user, args, platform, platform_user_id)
    if name == SEND_ANNOUNCEMENT.name:
        return await _send_announcement(session, user, args, platform, platform_user_id)
    if name == LIST_DOCUMENT_TEMPLATES.name:
        return await _list_document_templates(session, user)
    if name == DRAFT_DOCUMENT.name:
        return await _draft_document(session, user, args, platform, platform_user_id)
    if name == ANNOUNCE_COMPANY_EVENT.name:
        return await _announce_company_event(session, user, args, platform, platform_user_id)
    if name == LIST_COMPANY_EVENTS.name:
        return await _list_company_events(session, user, args)
    if name == EDIT_SPREADSHEET.name:
        return await _edit_spreadsheet(session, user, args, platform, platform_user_id)
    if name == TRANSFORM_PDF.name:
        return await _transform_pdf(session, user, args, platform, platform_user_id)
    if name == LIST_PRINTERS.name:
        return await _list_printers()
    if name == PRINT_DOCUMENT.name:
        return await _print_document(session, user, args, platform, platform_user_id)
    if name == GET_USAGE_HELP.name:
        return await _get_usage_help(session, user, args)
    return {"error": "Không có công cụ này."}


__all__ = [
    "ACTION_CONFIRMING_TOOLS",
    "ACTION_TOOLS",
    "ACTION_TOOL_NAMES",
    "ACTION_TOOL_PERMISSIONS",
    "execute_action_tool",
]
