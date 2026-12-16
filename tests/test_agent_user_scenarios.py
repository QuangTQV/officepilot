from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from apps.agent_runtime import hr_tools
from apps.agent_runtime.loop import run_agent_turn
from apps.core.app.models.email import EmailMessage, VerificationItem
from apps.core.app.models.hr import (
    Department,
    Employee,
    LeaveBalance,
    LeaveRequest,
    Permission,
    Role,
    RolePermission,
    User,
    UserPermissionOverride,
)
from packages.llm_gateway import Block, ChatResponse, LLMGateway, ToolSpec
from packages.llm_gateway.providers.fake import FakeProvider


class AsyncSessionAdapter:
    """Expose async SQLAlchemy calls over a synchronous, isolated SQLite session."""

    def __init__(self, session: Session) -> None:
        self.session = session

    async def scalar(self, statement: Any) -> Any:
        return self.session.scalar(statement)

    async def scalars(self, statement: Any) -> Any:
        return self.session.scalars(statement)

    def add(self, row: Any) -> None:
        self.session.add(row)

    async def flush(self) -> None:
        self.session.flush()


@pytest.fixture
def hr_fixture() -> tuple[AsyncSessionAdapter, User, Employee, Employee]:
    engine = create_engine("sqlite://")
    tables = [
        EmailMessage.__table__,
        Department.__table__,
        Employee.__table__,
        Role.__table__,
        Permission.__table__,
        RolePermission.__table__,
        User.__table__,
        UserPermissionOverride.__table__,
        LeaveBalance.__table__,
        LeaveRequest.__table__,
        VerificationItem.__table__,
    ]
    for table in tables:
        table.create(engine)

    session = Session(engine)
    department = Department(name="Phòng thử nghiệm")
    employee = Employee(employee_code="NV-104", full_name="Nguyễn An", status="active")
    colleague = Employee(employee_code="NV-208", full_name="Trần Bình", status="active")
    role = Role(code="journey_employee", name="Nhân viên kiểm thử")
    leave_permission = Permission(
        code="hr.leave.read", description="Đọc số dư phép", scope_type="employee"
    )
    salary_permission = Permission(
        code="hr.salary.read", description="Đọc lương", scope_type="employee"
    )
    session.add_all([department, employee, colleague, role, leave_permission, salary_permission])
    session.flush()
    employee.department_id = department.id
    colleague.department_id = department.id
    session.add_all(
        [
            RolePermission(role_id=role.id, permission_id=leave_permission.id, scope="self"),
            LeaveBalance(
                employee_id=employee.id,
                year=2026,
                entitled_days=12,
                used_days=4,
                remaining_days=8,
            ),
            User(employee_id=employee.id, role_id=role.id, is_active=True),
        ]
    )
    session.commit()
    user = session.query(User).filter_by(employee_id=employee.id).one()
    yield_value = (AsyncSessionAdapter(session), user, employee, colleague)
    try:
        yield yield_value
    finally:
        session.close()
        engine.dispose()


def _gateway(tmp_path: Path, provider: FakeProvider) -> LLMGateway:
    config = tmp_path / "llm.yaml"
    config.write_text(
        "profiles:\n  agent_main:\n    provider: fake\n    data_policy: local_only\n",
        encoding="utf-8",
    )
    gateway = LLMGateway(str(config), sensitive_data_local_only=True)
    gateway._provider = lambda _config: provider
    return gateway


async def _validate(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    from apps.agent_runtime.hr_tools import validate_tool_arguments

    return await validate_tool_arguments(name, arguments)


@pytest.mark.asyncio
async def test_employee_asks_own_leave_balance_and_gets_database_backed_answer(
    tmp_path: Path, hr_fixture: tuple[AsyncSessionAdapter, User, Employee, Employee]
) -> None:
    provider = FakeProvider(
        [
            ChatResponse(
                [
                    Block(
                        "tool_use",
                        tool_use_id="leave-balance-1",
                        name="get_leave_balance",
                        input={"employee_code": "NV-104", "year": 2026},
                    )
                ],
                "tool_use",
            ),
            ChatResponse(
                [Block("text", text="Năm 2026 bạn còn 8 ngày phép năm.")], "end_turn"
            ),
        ]
    )
    session, user, _employee, _colleague = hr_fixture

    async def execute(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return await hr_tools.execute_hr_tool(session, user, name, arguments)

    result = await run_agent_turn(
        _gateway(tmp_path, provider),
        [hr_tools.GET_LEAVE_BALANCE],
        "HR ơi, năm nay em còn bao nhiêu ngày phép?",
        execute,
        _validate,
    )

    assert result.text == "Năm 2026 bạn còn 8 ngày phép năm."
    tool_result = result.messages[2].content[0]
    assert tool_result.text is not None
    assert '"remaining_days": 8' in tool_result.text
    assert len(provider.requests) == 2


@pytest.mark.asyncio
async def test_employee_request_for_colleague_salary_does_not_reveal_salary(
    tmp_path: Path,
    hr_fixture: tuple[AsyncSessionAdapter, User, Employee, Employee],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = FakeProvider(
        [
            ChatResponse(
                [
                    Block(
                        "tool_use",
                        tool_use_id="salary-1",
                        name="get_salary_info",
                        input={"employee_code": "NV-208"},
                    )
                ],
                "tool_use",
            ),
            ChatResponse(
                [Block("text", text="Bạn không có quyền xem thông tin này.")], "end_turn"
            ),
        ]
    )
    session, user, _employee, _colleague = hr_fixture
    denied_audits: list[tuple[str, str]] = []

    async def record_denial(_session: Any, **kwargs: Any) -> None:
        denied_audits.append((kwargs["action"], kwargs["object_type"]))

    monkeypatch.setattr("apps.core.app.rbac.authorize.append_audit", record_denial)

    async def execute(_name: str, _arguments: dict[str, Any]) -> dict[str, Any]:
        return await hr_tools.execute_hr_tool(
            session, user, "get_salary_info", {"employee_code": "NV-208"}
        )

    result = await run_agent_turn(
        _gateway(tmp_path, provider),
        [hr_tools.GET_SALARY_INFO],
        "Cho tôi xem lương của NV-208 với.",
        execute,
        _validate,
    )

    assert result.text == "Bạn không có quyền xem thông tin này."
    tool_result = result.messages[2].content[0]
    assert tool_result.text is not None
    assert "Không tìm thấy nhân viên trong phạm vi được phép" in tool_result.text
    assert "NV-208" not in result.text
    assert "đồng" not in result.text
    assert denied_audits == [("permission_denied", "permission")]


@pytest.mark.asyncio
async def test_ambiguous_leave_request_asks_for_dates_without_calling_a_write_tool(
    tmp_path: Path,
) -> None:
    provider = FakeProvider(
        [
            ChatResponse(
                [
                    Block(
                        "text",
                        text=(
                            "Bạn muốn nghỉ ngày thứ Sáu nào? Vui lòng cho mình ngày bắt đầu "
                            "và ngày kết thúc cụ thể để HR xác minh."
                        ),
                    )
                ],
                "end_turn",
            )
        ]
    )
    executed: list[str] = []

    async def execute(name: str, _arguments: dict[str, Any]) -> dict[str, Any]:
        executed.append(name)
        return {"created": True}

    result = await run_agent_turn(
        _gateway(tmp_path, provider),
        [ToolSpec("get_leave_balance", "Tra cứu số phép của chính mình", {})],
        "Cho em xin nghỉ thứ Sáu tuần sau nhé.",
        execute,
        _validate,
    )

    assert "ngày bắt đầu" in result.text
    assert "ngày kết thúc" in result.text
    assert executed == []
    assert len(provider.requests) == 1
