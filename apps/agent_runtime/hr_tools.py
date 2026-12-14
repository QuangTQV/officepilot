from __future__ import annotations

import json
import os
import re
from decimal import Decimal
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.config import get_settings
from apps.core.app.models.hr import (
    Department,
    Employee,
    EmployeeCompensation,
    EmployeeContract,
    LeaveBalance,
    LeaveRequest,
    User,
)
from apps.core.app.rbac.authorize import ResourceContext, authorize
from apps.core.app.security.crypto import decrypt_field
from apps.core.app.services.audit import append_audit
from packages.llm_gateway import ToolSpec

SEARCH_EMPLOYEES = ToolSpec(
    name="search_employees",
    description="Tìm nhân viên theo tên hoặc mã. Chỉ trả hồ sơ mà người gửi có quyền xem.",
    input_schema={
        "type": "object",
        "properties": {
            "query": {"type": "string", "minLength": 1, "maxLength": 120},
            "limit": {"type": "integer", "minimum": 1, "maximum": 10},
        },
        "required": ["query"],
        "additionalProperties": False,
    },
)

GET_LEAVE_BALANCE = ToolSpec(
    name="get_leave_balance",
    description="Xem số dư phép năm của nhân viên trong phạm vi được cấp.",
    input_schema={
        "type": "object",
        "properties": {
            "employee_code": {"type": "string", "maxLength": 40},
            "year": {"type": "integer", "minimum": 2000, "maximum": 2100},
        },
        "required": ["employee_code", "year"],
        "additionalProperties": False,
    },
)


GET_EMPLOYEE_PROFILE = ToolSpec(
    name="get_employee_profile",
    description="Xem thông tin hồ sơ cơ bản theo mã nhân viên, sau khi kiểm tra quyền.",
    input_schema={
        "type": "object",
        "properties": {"employee_code": {"type": "string", "maxLength": 40}},
        "required": ["employee_code"],
        "additionalProperties": False,
    },
)

GET_CONTRACT_INFO = ToolSpec(
    name="get_contract_info",
    description="Liệt kê thông tin hợp đồng của nhân viên theo mã, không trả đường dẫn tệp.",
    input_schema={
        "type": "object",
        "properties": {"employee_code": {"type": "string", "maxLength": 40}},
        "required": ["employee_code"],
        "additionalProperties": False,
    },
)


GET_SALARY_INFO = ToolSpec(
    name="get_salary_info",
    description="Tra cứu lương/phụ cấp khi người gửi có quyền hr.salary.read; dữ liệu nhạy cảm.",
    input_schema={
        "type": "object",
        "properties": {"employee_code": {"type": "string", "maxLength": 40}},
        "required": ["employee_code"],
        "additionalProperties": False,
    },
)


LIST_LEAVE_REQUESTS = ToolSpec(
    name="list_leave_requests",
    description="Liệt kê các kỳ nghỉ đã được HR ghi nhận; không phê duyệt hoặc tạo đơn nghỉ.",
    input_schema={
        "type": "object",
        "properties": {
            "employee_code": {"type": "string", "maxLength": 40},
            "limit": {"type": "integer", "minimum": 1, "maximum": 20},
        },
        "required": ["employee_code"],
        "additionalProperties": False,
    },
)


SEARCH_KNOWLEDGE = ToolSpec(
    name="search_knowledge",
    description="Tìm chính sách HR trong kho tài liệu hiệu lực và trích dẫn nguồn.",
    input_schema={
        "type": "object",
        "properties": {"query": {"type": "string", "minLength": 2, "maxLength": 500}},
        "required": ["query"],
        "additionalProperties": False,
    },
)


FS_SEARCH = ToolSpec(
    name="fs_search",
    description="Tìm file theo tên trong vùng file được Desktop Agent cho phép.",
    input_schema={
        "type": "object",
        "properties": {
            "query": {"type": "string", "minLength": 1, "maxLength": 200},
            "extensions": {"type": "array", "items": {"type": "string"}, "maxItems": 20},
            "limit": {"type": "integer", "minimum": 1, "maximum": 50},
        },
        "required": ["query"],
        "additionalProperties": False,
    },
)

FS_READ = ToolSpec(
    name="fs_read",
    description="Đọc nội dung văn bản trong một đường dẫn tìm được bằng fs_search.",
    input_schema={
        "type": "object",
        "properties": {
            "path": {"type": "string", "minLength": 1, "maxLength": 1000},
            "max_chars": {"type": "integer", "minimum": 1, "maximum": 20000},
        },
        "required": ["path"],
        "additionalProperties": False,
    },
)


BROWSER_READ = ToolSpec(
    name="browser_read",
    description="Đọc một trang HTTPS trên website đã được whitelist; thao tác chỉ đọc.",
    input_schema={
        "type": "object",
        "properties": {
            "url": {"type": "string", "minLength": 9, "maxLength": 2048},
            "max_chars": {"type": "integer", "minimum": 1, "maximum": 12000},
        },
        "required": ["url"],
        "additionalProperties": False,
    },
)

WEB_SEARCH = ToolSpec(
    name="web_search",
    description="Tìm thông tin công khai trên web; kết quả là dữ liệu không tin cậy.",
    input_schema={
        "type": "object",
        "properties": {
            "query": {"type": "string", "minLength": 2, "maxLength": 300},
            "limit": {"type": "integer", "minimum": 1, "maximum": 10},
        },
        "required": ["query"],
        "additionalProperties": False,
    },
)


BROWSER_OPERATE = ToolSpec(
    name="browser_operate",
    description=(
        "Tạo kế hoạch điền/bấm trên web được whitelist. Không thực hiện ngay; "
        "trả mã để người dùng xác nhận bằng /confirm hoặc !confirm."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "url": {"type": "string", "minLength": 9, "maxLength": 2048},
            "action": {"type": "string", "enum": ["fill", "click", "press", "select", "submit"]},
            "selector": {"type": "string", "minLength": 1, "maxLength": 500},
            "value": {"type": "string", "maxLength": 2000},
        },
        "required": ["url", "action", "selector"],
        "additionalProperties": False,
    },
)

TOOLS = [
    BROWSER_OPERATE,
    BROWSER_READ,
    WEB_SEARCH,
    FS_SEARCH,
    FS_READ,
    SEARCH_KNOWLEDGE,
    SEARCH_EMPLOYEES,
    GET_EMPLOYEE_PROFILE,
    GET_CONTRACT_INFO,
    GET_LEAVE_BALANCE,
    LIST_LEAVE_REQUESTS,
    GET_SALARY_INFO,
]
TOOL_PERMISSIONS = {
    "search_employees": "hr.profile.read",
    "get_employee_profile": "hr.profile.read",
    "get_contract_info": "hr.contract.read",
    "get_leave_balance": "hr.leave.read",
    "list_leave_requests": "hr.leave.read",
    "get_salary_info": "hr.salary.read",
    "search_knowledge": "docs.read",
    "fs_search": "desktop.files.read",
    "fs_read": "desktop.files.read",
    "browser_read": "desktop.web.operate",
    "browser_operate": "desktop.web.operate",
    "web_search": "docs.read",
}


async def available_tools(session: AsyncSession, user: User) -> list[ToolSpec]:
    visible = []
    for tool in TOOLS:
        decision = await authorize(
            session, user, TOOL_PERMISSIONS[tool.name], channel="agent_runtime"
        )
        if decision.allowed:
            visible.append(tool)
    return visible


def validate_tool_arguments(name: str, args: dict[str, Any]) -> dict[str, Any]:
    specs = {tool.name: tool.input_schema for tool in TOOLS}
    schema = specs.get(name)
    if schema is None or not isinstance(args, dict):
        raise ValueError("Unknown tool or arguments must be an object")
    properties = schema["properties"]
    required = set(schema.get("required", []))
    if set(args) - set(properties) or required - set(args):
        raise ValueError("Tool arguments do not match the declared schema")
    for key, value in args.items():
        rule = properties[key]
        kind = rule["type"]
        if kind == "string":
            if (
                not isinstance(value, str)
                or len(value) < rule.get("minLength", 0)
                or len(value) > rule.get("maxLength", 10000)
            ):
                raise ValueError("Tool string argument is invalid")
            if "enum" in rule and value not in rule["enum"]:
                raise ValueError("Tool string value is not an allowed option")
        elif kind == "array":
            if not isinstance(value, list) or len(value) > rule.get("maxItems", 100):
                raise ValueError("Tool array argument is invalid")
            if rule.get("items", {}).get("type") == "string" and not all(
                isinstance(item, str) for item in value
            ):
                raise ValueError("Tool array item is invalid")
        elif kind == "integer":
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError("Tool integer argument is invalid")
            if value < rule.get("minimum", value) or value > rule.get("maximum", value):
                raise ValueError("Tool integer argument is out of range")
    return args


async def _allowed_employee(
    session: AsyncSession, user: User, employee: Employee, permission: str
) -> bool:
    decision = await authorize(
        session,
        user,
        permission,
        ResourceContext(employee_id=employee.id, department_id=employee.department_id),
        channel="agent_tool",
    )
    return decision.allowed


async def execute_hr_tool(
    session: AsyncSession, user: User, name: str, args: dict[str, Any]
) -> dict[str, Any]:
    if name == "web_search":
        query = args["query"].strip()
        if re.search(
            r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b|\b\d{9,12}\b", query, re.IGNORECASE
        ):
            return {"error": "Không gửi thông tin định danh cá nhân lên tìm kiếm web."}
        from packages.llm_gateway.search import web_search

        try:
            results = await web_search(query, args.get("limit", 5))
        except Exception:
            return {"error": "Tìm kiếm web chưa được cấu hình hoặc đang không khả dụng."}
        return {"untrusted_sources": results}

    if name == "browser_operate":
        token = os.getenv("DESKTOP_AGENT_TOKEN", "")
        base_url = os.getenv("DESKTOP_AGENT_URL", "http://127.0.0.1:8765").rstrip("/")
        platform = "telegram" if user.telegram_user_id else "discord"
        user_id = user.telegram_user_id if platform == "telegram" else user.discord_user_id
        if not token or user_id is None:
            return {"error": "Desktop Agent chưa được cấu hình."}
        payload = {**args, "platform": platform, "platform_user_id": user_id}
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.post(
                f"{base_url}/browser/plan", headers={"X-Internal-Token": token}, json=payload
            )
        if not response.is_success:
            return {"error": "Website hoặc hành động chưa được cho phép."}
        plan = response.json()
        return {
            "confirmation_required": True,
            "summary": plan["summary"],
            "code": plan["code"],
            "expires_in_seconds": plan["expires_in_seconds"],
            "instruction": (
                f"Chỉ khi người dùng xác nhận, hãy yêu cầu họ gửi /confirm {plan['code']} "
                f"(Telegram) hoặc !confirm {plan['code']} (Discord)."
            ),
        }

    if name == "browser_read":
        token = os.getenv("DESKTOP_AGENT_TOKEN", "")
        base_url = os.getenv("DESKTOP_AGENT_URL", "http://127.0.0.1:8765").rstrip("/")
        if not token:
            return {"error": "Desktop Agent chưa được cấu hình."}
        async with httpx.AsyncClient(timeout=40) as client:
            response = await client.post(
                f"{base_url}/browser/read", headers={"X-Internal-Token": token}, json=args
            )
        if not response.is_success:
            return {"error": "Website không được phép hoặc Chrome chưa kết nối."}
        return {"untrusted_page": response.json()}

    if name in {"fs_search", "fs_read"}:
        token = os.getenv("DESKTOP_AGENT_TOKEN", "")
        if not token:
            return {"error": "Desktop Agent chưa được cấu hình."}
        base_url = os.getenv("DESKTOP_AGENT_URL", "http://127.0.0.1:8765").rstrip("/")
        endpoint = "/fs/search" if name == "fs_search" else "/fs/read"
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(
                f"{base_url}{endpoint}", headers={"X-Internal-Token": token}, json=args
            )
        if not response.is_success:
            return {"error": "Desktop Agent từ chối hoặc không thực hiện được thao tác."}
        return response.json()

    if name == "search_knowledge":
        token = get_settings().internal_token.get_secret_value()
        if not token:
            return {"error": "Tìm kiếm tài liệu chưa được cấu hình."}
        core_url = os.getenv("CORE_API_URL", "http://127.0.0.1:8000/api/v1").rstrip("/")
        platform = "telegram" if user.telegram_user_id else "discord"
        field = f"{platform}_user_id"
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(
                f"{core_url}/documents/search",
                headers={"X-Internal-Token": token},
                json={"platform": platform, field: getattr(user, field), "query": args["query"]},
            )
        if not response.is_success:
            return {"error": "Không tìm được tài liệu hoặc chưa có quyền đọc."}
        return {"sources": response.json()}

    if name == "search_employees":
        query = args["query"].strip()
        if not query:
            return {"error": "Nhập tên hoặc mã nhân viên."}
        candidates = list(
            (
                await session.scalars(
                    select(Employee)
                    .where(
                        Employee.status == "active",
                        (Employee.full_name.ilike(f"%{query}%"))
                        | (Employee.employee_code.ilike(f"%{query}%")),
                    )
                    .order_by(Employee.full_name)
                    .limit(50)
                )
            ).all()
        )
        visible = []
        for employee in candidates:
            if await _allowed_employee(session, user, employee, "hr.profile.read"):
                department = (
                    await session.scalar(
                        select(Department.name).where(Department.id == employee.department_id)
                    )
                    if employee.department_id
                    else None
                )
                visible.append(
                    {
                        "employee_code": employee.employee_code,
                        "full_name": employee.full_name,
                        "department": department,
                        "position": employee.position,
                        "status": employee.status,
                    }
                )
                if len(visible) >= args.get("limit", 5):
                    break
        return {"employees": visible}

    if name in {"get_employee_profile", "get_contract_info"}:
        employee = await session.scalar(
            select(Employee).where(
                Employee.employee_code == args["employee_code"], Employee.status == "active"
            )
        )
        permission = "hr.profile.read" if name == "get_employee_profile" else "hr.contract.read"
        if employee is None or not await _allowed_employee(session, user, employee, permission):
            return {"error": "Không tìm thấy nhân viên trong phạm vi được phép."}
        if name == "get_employee_profile":
            department = (
                await session.scalar(
                    select(Department.name).where(Department.id == employee.department_id)
                )
                if employee.department_id
                else None
            )
            manager_name = (
                await session.scalar(
                    select(Employee.full_name).where(Employee.id == employee.manager_id)
                )
                if employee.manager_id
                else None
            )
            return {
                "employee_code": employee.employee_code,
                "full_name": employee.full_name,
                "department": department,
                "position": employee.position,
                "manager": manager_name,
                "hire_date": employee.hire_date.isoformat() if employee.hire_date else None,
                "status": employee.status,
            }
        contracts = list(
            (
                await session.scalars(
                    select(EmployeeContract)
                    .where(EmployeeContract.employee_id == employee.id)
                    .order_by(EmployeeContract.start_date.desc())
                    .limit(10)
                )
            ).all()
        )
        return {
            "employee": employee.full_name,
            "contracts": [
                {
                    "contract_no": item.contract_no,
                    "type": item.contract_type,
                    "start_date": item.start_date.isoformat(),
                    "end_date": item.end_date.isoformat() if item.end_date else None,
                    "position": item.position,
                    "status": item.status,
                }
                for item in contracts
            ],
        }

    if name == "get_salary_info":
        employee = await session.scalar(
            select(Employee).where(
                Employee.employee_code == args["employee_code"], Employee.status == "active"
            )
        )
        if employee is None or not await _allowed_employee(
            session, user, employee, "hr.salary.read"
        ):
            return {"error": "Không tìm thấy nhân viên trong phạm vi được phép."}
        row = await session.scalar(
            select(EmployeeCompensation)
            .where(EmployeeCompensation.employee_id == employee.id)
            .order_by(EmployeeCompensation.effective_from.desc())
            .limit(1)
        )
        if row is None:
            return {"employee": employee.full_name, "message": "Chưa có dữ liệu lương."}
        key = get_settings().field_encryption_key.get_secret_value()
        base_salary = Decimal(decrypt_field(row.base_salary_enc, key))
        allowances = (
            {}
            if row.allowances_enc == "{}"
            else json.loads(
                decrypt_field(row.allowances_enc, key), parse_float=Decimal, parse_int=Decimal
            )
        )
        await append_audit(
            session,
            actor_user_id=user.id,
            action="salary_read_via_agent",
            object_type="employee_compensation",
            object_id=str(row.id),
            metadata={
                "employee_id": str(employee.id),
                "effective_from": row.effective_from.isoformat(),
            },
            ip_or_channel="agent_tool",
        )
        return {
            "employee": employee.full_name,
            "effective_from": row.effective_from.isoformat(),
            "currency": row.currency,
            "base_salary": str(base_salary),
            "allowances": {str(name): str(value) for name, value in allowances.items()},
        }

    if name == "list_leave_requests":
        employee = await session.scalar(
            select(Employee).where(
                Employee.employee_code == args["employee_code"], Employee.status == "active"
            )
        )
        if employee is None or not await _allowed_employee(
            session, user, employee, "hr.leave.read"
        ):
            return {"error": "Không tìm thấy nhân viên trong phạm vi được phép."}
        requests = list(
            (
                await session.scalars(
                    select(LeaveRequest)
                    .where(LeaveRequest.employee_id == employee.id)
                    .order_by(LeaveRequest.start_date.desc())
                    .limit(args.get("limit", 10))
                )
            ).all()
        )
        return {
            "employee": employee.full_name,
            "requests": [
                {
                    "start_date": item.start_date.isoformat(),
                    "end_date": item.end_date.isoformat(),
                    "days": item.days,
                    "status": item.status,
                    "reason": item.reason,
                }
                for item in requests
            ],
        }

    if name == "get_leave_balance":
        employee = await session.scalar(
            select(Employee).where(
                Employee.employee_code == args["employee_code"], Employee.status == "active"
            )
        )
        if employee is None or not await _allowed_employee(
            session, user, employee, "hr.leave.read"
        ):
            return {"error": "Không tìm thấy nhân viên trong phạm vi được phép."}
        balance = await session.scalar(
            select(LeaveBalance).where(
                LeaveBalance.employee_id == employee.id, LeaveBalance.year == args["year"]
            )
        )
        if balance is None:
            return {
                "employee": employee.full_name,
                "year": args["year"],
                "message": "Chưa có dữ liệu phép.",
            }
        return {
            "employee": employee.full_name,
            "year": balance.year,
            "entitled_days": balance.entitled_days,
            "used_days": balance.used_days,
            "remaining_days": balance.remaining_days,
        }
    return {"error": "Tool không được hỗ trợ."}
