import uuid
from types import SimpleNamespace
from typing import Any

from apps.agent_runtime import hr_tools


class _Session:
    def __init__(self, employees: dict[uuid.UUID, Any], by_code: Any = None) -> None:
        self.employees = employees
        self.by_code = by_code
        self.scalar_calls = 0

    async def get(self, _model: Any, key: Any) -> Any:
        return self.employees.get(key)

    async def scalar(self, _statement: Any) -> Any:
        self.scalar_calls += 1
        return self.by_code


def _employee(status: str = "active") -> Any:
    return SimpleNamespace(id=uuid.uuid4(), status=status)


async def test_omitted_code_resolves_sender_linked_employee():
    own = _employee()
    session = _Session({own.id: own})
    user = SimpleNamespace(employee_id=own.id)
    assert await hr_tools._lookup_employee(session, user, {}) is own
    assert session.scalar_calls == 0


async def test_omitted_code_without_linked_or_active_profile_finds_nobody():
    terminated = _employee(status="terminated")
    session = _Session({terminated.id: terminated})
    assert await hr_tools._lookup_employee(session, SimpleNamespace(employee_id=None), {}) is None
    user = SimpleNamespace(employee_id=terminated.id)
    assert await hr_tools._lookup_employee(session, user, {}) is None


async def test_explicit_code_queries_by_code_not_sender():
    colleague = _employee()
    own = _employee()
    session = _Session({own.id: own}, by_code=colleague)
    user = SimpleNamespace(employee_id=own.id)
    assert await hr_tools._lookup_employee(session, user, {"employee_code": "NV02"}) is colleague
    assert session.scalar_calls == 1


def test_lookup_tools_no_longer_require_employee_code():
    for spec in (
        hr_tools.GET_LEAVE_BALANCE,
        hr_tools.LIST_LEAVE_REQUESTS,
        hr_tools.GET_EMPLOYEE_PROFILE,
        hr_tools.GET_CONTRACT_INFO,
        hr_tools.GET_SALARY_INFO,
    ):
        assert "employee_code" not in spec.input_schema.get("required", [])
