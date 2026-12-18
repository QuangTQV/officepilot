import uuid
from collections import deque
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from cryptography.fernet import Fernet

from apps.agent_runtime import hr_tools
from apps.core.app.config import get_settings
from apps.core.app.services import leave_submissions as ls

CALENDAR = {"working_days": [0, 1, 2, 3, 4], "holidays": ["2026-12-25"]}
TODAY = date(2026, 12, 16)  # Wednesday


@pytest.fixture(autouse=True)
def secrets_and_stubs(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("APP_SECRET_KEY", "k" * 48)
    monkeypatch.setenv("FIELD_ENCRYPTION_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()
    monkeypatch.setattr(ls, "get_leave_calendar_config", AsyncMock(return_value=CALENDAR))
    monkeypatch.setattr(ls, "append_audit", AsyncMock())
    monkeypatch.setattr(ls, "authorize", AsyncMock(return_value=SimpleNamespace(allowed=True)))
    # These tests cover the "submit" mode; the default drafts an email instead.
    monkeypatch.setattr(
        hr_tools,
        "get_leave_chat_config",
        AsyncMock(return_value={"mode": "submit", "email_to": "", "extra_note": ""}),
    )
    yield
    get_settings.cache_clear()


class _Result:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return self._rows


class _Session:
    """Answers queries in the order the service issues them."""

    def __init__(self, scalars: list[list[Any]] = (), scalar: list[Any] = (), objects=None):
        self._scalars = deque(scalars)
        self._scalar = deque(scalar)
        self.objects = objects or {}
        self.added: list[Any] = []

    async def scalars(self, _statement: Any) -> _Result:
        return _Result(self._scalars.popleft())

    async def scalar(self, _statement: Any) -> Any:
        return self._scalar.popleft()

    async def get(self, _model: Any, key: Any) -> Any:
        return self.objects.get(str(key))

    def add(self, obj: Any) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = uuid.uuid4()
        self.added.append(obj)

    async def flush(self) -> None:
        return None


def _people():
    employee = SimpleNamespace(
        id=uuid.uuid4(),
        employee_code="NV-DEMO-01",
        full_name="Nguyễn Văn Demo",
        status="active",
        department_id=None,
    )
    user = SimpleNamespace(
        id=uuid.uuid4(), employee_id=employee.id, telegram_user_id=111, discord_user_id=None
    )
    return employee, user


async def _prepare(session: _Session, user: Any, employee: Any, **overrides: Any) -> dict:
    values = {
        "start": date(2026, 12, 21),
        "end": date(2026, 12, 22),
        "start_session": "full",
        "end_session": "full",
        "reason": "Việc gia đình",
        "platform": "telegram",
        "platform_user_id": 111,
        "today": TODAY,
    }
    values.update(overrides)
    return await ls.prepare_leave_submission(session, user, employee, **values)


def test_validate_period_counts_working_days_and_skips_holidays():
    assert (
        ls.validate_period(date(2026, 12, 21), date(2026, 12, 25), "full", "full", TODAY, CALENDAR)
        == 4
    )
    assert (
        ls.validate_period(date(2026, 12, 21), date(2026, 12, 21), "pm", "pm", TODAY, CALENDAR)
        == 0.5
    )


@pytest.mark.parametrize(
    ("start", "end", "start_session", "end_session", "message"),
    [
        (date(2026, 12, 22), date(2026, 12, 21), "full", "full", "sau hoặc bằng"),
        (date(2026, 12, 31), date(2027, 1, 2), "full", "full", "qua năm mới"),
        (date(2026, 12, 21), date(2026, 12, 21), "am", "pm", "cùng buổi"),
        (date(2026, 12, 19), date(2026, 12, 20), "full", "full", "không có ngày làm việc"),
        (date(2026, 10, 1), date(2026, 10, 2), "full", "full", "trong vòng"),
        (date(2026, 12, 21), date(2026, 12, 21), "night", "night", "Buổi nghỉ"),
    ],
)
def test_validate_period_rejects_unclear_or_invalid_ranges(
    start, end, start_session, end_session, message
):
    with pytest.raises(ls.LeaveSubmissionError, match=message):
        ls.validate_period(start, end, start_session, end_session, TODAY, CALENDAR)


async def test_prepare_stores_encrypted_reason_and_hash_bound_payload():
    employee, user = _people()
    session = _Session(scalars=[[], []], scalar=[SimpleNamespace(remaining_days=1.0)])
    draft = await _prepare(session, user, employee)
    item = session.added[0]
    assert len(draft["code"]) == 8 and set(draft["code"]) <= set(ls.CODE_ALPHABET)
    assert draft["days"] == 2 and draft["insufficient_balance"] is True
    assert item.status == "awaiting_confirmation" and item.source == "chat"
    assert item.ref_id is None and item.confirmation_code_hash == ls.code_hash(draft["code"])
    assert "Việc gia đình" not in str(item.payload)
    assert ls.submission_reason(item) == "Việc gia đình"
    assert item.payload["payload_hash"] == ls.payload_hash(str(item.id), item.payload)


async def test_prepare_refuses_a_chat_identity_that_is_not_the_sender():
    employee, user = _people()
    with pytest.raises(ls.LeaveSubmissionError, match="không khớp"):
        await _prepare(_Session(), user, employee, platform_user_id=999)


async def test_prepare_refuses_overlap_with_approved_leave():
    employee, user = _people()
    approved = SimpleNamespace(
        start_date=date(2026, 12, 22),
        end_date=date(2026, 12, 22),
        start_session="full",
        end_session="full",
    )
    with pytest.raises(ls.LeaveSubmissionError, match="trùng"):
        await _prepare(_Session(scalars=[[approved]]), user, employee)


async def test_prepare_refuses_duplicate_waiting_request_but_ignores_expired_drafts():
    employee, user = _people()
    waiting = SimpleNamespace(
        status="open",
        expires_at=None,
        payload={"start_date": "2026-12-21", "end_date": "2026-12-22"},
    )
    with pytest.raises(ls.LeaveSubmissionError, match="đang chờ"):
        await _prepare(_Session(scalars=[[], [waiting]]), user, employee)
    expired = SimpleNamespace(
        status="awaiting_confirmation",
        expires_at=datetime.now(UTC) - timedelta(minutes=1),
        payload={"start_date": "2026-12-21", "end_date": "2026-12-22"},
    )
    await _prepare(_Session(scalars=[[], [expired]], scalar=[None]), user, employee)


async def _prepared_item():
    employee, user = _people()
    session = _Session(scalars=[[], []], scalar=[None])
    draft = await _prepare(session, user, employee)
    return employee, user, session.added[0], draft["code"]


async def test_confirm_moves_submission_into_hr_queue_once():
    employee, user, item, code = await _prepared_item()
    session = _Session(scalar=[item], objects={str(employee.id): employee})
    confirmed = await ls.confirm_leave_submission(session, user, "telegram", 111, code)
    assert confirmed.status == "open"
    assert confirmed.confirmation_code_hash is None and confirmed.expires_at is None
    with pytest.raises(ls.LeaveSubmissionError, match="đã được xác nhận"):
        await ls.confirm_leave_submission(
            _Session(scalar=[item], objects={str(employee.id): employee}),
            user,
            "telegram",
            111,
            code,
        )


async def test_confirm_expires_stale_codes():
    employee, user, item, code = await _prepared_item()
    item.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    with pytest.raises(ls.LeaveSubmissionError, match="hết hạn"):
        await ls.confirm_leave_submission(_Session(scalar=[item]), user, "telegram", 111, code)
    assert item.status == "expired" and item.confirmation_code_hash is None


async def test_confirm_rejects_tampered_payload():
    employee, user, item, code = await _prepared_item()
    item.payload = {**item.payload, "end_date": "2026-12-31"}
    with pytest.raises(ls.LeaveSubmissionError, match="không còn hợp lệ"):
        await ls.confirm_leave_submission(_Session(scalar=[item]), user, "telegram", 111, code)
    assert item.status == "expired"


async def test_confirm_from_another_platform_identity_is_not_found():
    employee, user, item, code = await _prepared_item()
    with pytest.raises(ls.SubmissionNotFound):
        await ls.confirm_leave_submission(_Session(scalar=[item]), user, "telegram", 222, code)
    with pytest.raises(ls.SubmissionNotFound):
        await ls.confirm_leave_submission(_Session(scalar=[None]), user, "telegram", 111, code)


async def test_confirm_requires_permission_still_granted(monkeypatch: pytest.MonkeyPatch):
    employee, user, item, code = await _prepared_item()
    monkeypatch.setattr(ls, "authorize", AsyncMock(return_value=SimpleNamespace(allowed=False)))
    with pytest.raises(ls.LeaveSubmissionError, match="không còn quyền"):
        await ls.confirm_leave_submission(
            _Session(scalar=[item], objects={str(employee.id): employee}),
            user,
            "telegram",
            111,
            code,
        )
    assert item.status == "awaiting_confirmation"


async def test_tool_returns_confirm_command_and_never_claims_approval(
    monkeypatch: pytest.MonkeyPatch,
):
    employee, user = _people()
    monkeypatch.setattr(hr_tools, "_lookup_employee", AsyncMock(return_value=employee))
    monkeypatch.setattr(hr_tools, "_allowed_employee", AsyncMock(return_value=True))
    session = _Session(scalars=[[], []], scalar=[SimpleNamespace(remaining_days=10.0)])
    result = await hr_tools.execute_hr_tool(
        session,
        user,
        "submit_leave_request",
        {"start_date": "2026-12-21", "end_date": "2026-12-22"},
        platform="telegram",
        platform_user_id=111,
    )
    assert result["status"] == "awaiting_sender_confirmation"
    assert result["confirm_command"].startswith("/confirm ")
    assert "Chưa gửi HR" in result["note"] and "warning" not in result
    # Today's balance and the balance after approval are both explicit (10 → 8).
    assert result["leave_balance_now"] == 10.0 and result["leave_balance_if_approved"] == 8.0


async def test_tool_reports_bad_dates_and_missing_chat_identity(monkeypatch: pytest.MonkeyPatch):
    employee, user = _people()
    monkeypatch.setattr(hr_tools, "_lookup_employee", AsyncMock(return_value=employee))
    monkeypatch.setattr(hr_tools, "_allowed_employee", AsyncMock(return_value=True))
    bad = await hr_tools.execute_hr_tool(
        _Session(), user, "submit_leave_request", {"start_date": "21/12/2026", "end_date": "x"}
    )
    assert "YYYY-MM-DD" in bad["error"]
    no_chat = await hr_tools.execute_hr_tool(
        _Session(),
        user,
        "submit_leave_request",
        {"start_date": "2026-12-21", "end_date": "2026-12-21"},
    )
    assert "Telegram hoặc Discord" in no_chat["error"]


async def test_tool_refuses_sender_without_permission(monkeypatch: pytest.MonkeyPatch):
    employee, user = _people()
    monkeypatch.setattr(hr_tools, "_lookup_employee", AsyncMock(return_value=employee))
    monkeypatch.setattr(hr_tools, "_allowed_employee", AsyncMock(return_value=False))
    result = await hr_tools.execute_hr_tool(
        _Session(),
        user,
        "submit_leave_request",
        {"start_date": "2026-12-21", "end_date": "2026-12-21"},
        platform="telegram",
        platform_user_id=111,
    )
    assert "không có quyền" in result["error"]
