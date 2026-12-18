"""Files sent in chat: stored encrypted, readable only by the sender's own jobs."""

import io
import os
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from cryptography.fernet import Fernet

from apps.core.app.config import get_settings
from apps.core.app.rbac.seed import ROLE_PERMISSION_DEFAULTS
from apps.telegram_gateway.job_api import ack_text, chat_file_error


@pytest.fixture(autouse=True)
def secrets(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("APP_SECRET_KEY", "k" * 48)
    monkeypatch.setenv("FIELD_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("INTERNAL_TOKEN", "t" * 40)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_every_role_may_send_files_to_the_assistant():
    for role, grants in ROLE_PERMISSION_DEFAULTS.items():
        assert ("chat.files.read", "none") in grants, role


def test_gateway_messages():
    first = ack_text({"id": "1234567890", "queue_position": 1})
    assert "#1" in first and "12345678" not in first
    third = ack_text({"id": "1234567890", "queue_position": 3})
    assert "#3" in third and "2 yêu cầu trước anh/chị" in third and "12345678" not in third
    assert "20 MB" in chat_file_error(httpx.Response(500))
    detail = httpx.Response(422, json={"detail": "PDF có mật khẩu nên không đọc được."})
    assert chat_file_error(detail) == "PDF có mật khẩu nên không đọc được."


@pytest.mark.asyncio
async def test_zip_attachment_forces_local_processing_only_for_owner_and_active_file():
    from apps.workers.queue_worker import attachment_requires_local

    owner_id = uuid.uuid4()
    file_id = uuid.uuid4()
    zip_file = SimpleNamespace(
        user_id=owner_id,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
        kind="zip",
    )

    class Session:
        async def get(self, _model, requested_id):
            return zip_file if requested_id == file_id else None

    attachments = [{"chat_file_id": str(file_id)}]
    assert await attachment_requires_local(Session(), owner_id, attachments) is True
    assert await attachment_requires_local(Session(), uuid.uuid4(), attachments) is False

    zip_file.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    assert await attachment_requires_local(Session(), owner_id, attachments) is False


DATABASE_URL = os.getenv("OFFICEPILOT_TEST_DATABASE_URL")


def _xlsx() -> bytes:
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    for row in (
        ["Phòng ban", "Họ tên", "Lương"],
        ["Kế toán", "A", 15000000],
        ["Kế toán", "B", 18000000],
        ["Kinh doanh", "C", 22000000],
    ):
        sheet.append(row)
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


@pytest.mark.skipif(not DATABASE_URL, reason="needs a migrated throwaway PostgreSQL database")
async def test_chat_file_upload_read_and_analyse(monkeypatch):
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from apps.agent_runtime.hr_tools import execute_hr_tool
    from apps.core.app.db import get_db
    from apps.core.app.main import app
    from apps.core.app.models.audit import AuditLog
    from apps.core.app.models.email import VerificationItem
    from apps.core.app.models.hr import Employee, Role, User
    from apps.core.app.models.jobs import ChatFile
    from apps.core.app.rbac.seed import seed_rbac
    from apps.workers import queue_worker

    engine = create_async_engine(DATABASE_URL)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    tag = uuid.uuid4().hex[:6].upper()
    tg_id = int(uuid.uuid4().int % 10**9) + 10**9
    async with factory() as session:
        await seed_rbac(session)
        roles = {r.code: r for r in (await session.scalars(select(Role))).all()}
        emp = Employee(employee_code=f"F-{tag}", full_name="Nhân viên F", status="active")
        other_emp = Employee(employee_code=f"G-{tag}", full_name="Nhân viên G", status="active")
        session.add_all([emp, other_emp])
        await session.flush()
        owner = User(role_id=roles["employee"].id, employee_id=emp.id, telegram_user_id=tg_id)
        other = User(
            role_id=roles["employee"].id, employee_id=other_emp.id, telegram_user_id=tg_id + 1
        )
        session.add_all([owner, other])
        # Regression: chat leave drafts use a 21-character status.
        session.add(
            VerificationItem(
                item_type="leave_request",
                source="chat",
                reason_code="chat_leave_submission",
                status="awaiting_confirmation",
                payload={},
            )
        )
        await session.commit()

    async def override_db():
        async with factory() as s:
            yield s

    app.dependency_overrides[get_db] = override_db
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
    headers = {"X-Internal-Token": "t" * 40}
    form = {"platform": "telegram", "bot": "employee", "telegram_user_id": str(tg_id)}
    try:
        denied = await client.post(
            "/api/v1/chat-files", data=form, files={"file": ("a.xlsx", _xlsx())}
        )
        assert denied.status_code == 401
        bad = await client.post(
            "/api/v1/chat-files", data=form, headers=headers, files={"file": ("a.exe", b"MZ")}
        )
        assert bad.status_code == 422
        uploaded = await client.post(
            "/api/v1/chat-files",
            data=form,
            headers=headers,
            files={"file": ("../../luong.xlsx", _xlsx())},
        )
        assert uploaded.status_code == 201, uploaded.text
        info = uploaded.json()
        assert info["filename"] == "luong.xlsx" and info["kind"] == "xlsx"
    finally:
        await client.aclose()
        app.dependency_overrides.clear()

    async with factory() as session:
        row = await session.get(ChatFile, uuid.UUID(info["id"]))
        assert "Kinh doanh" not in row.text_enc and "Kinh doanh" not in row.content_enc
        owner_row = await session.get(User, owner.id)
        other_row = await session.get(User, other.id)

        read = await execute_hr_tool(session, owner_row, "read_chat_file", {"file_id": info["id"]})
        assert "Kinh doanh" in read["untrusted_content"]
        summed = await execute_hr_tool(
            session,
            owner_row,
            "analyze_table",
            {
                "file_id": info["id"],
                "group_by": ["Phòng ban"],
                "aggregates": [{"op": "sum", "column": "Lương"}],
                "sort": [{"column": "Phòng ban"}],
            },
        )
        assert summed["untrusted_table"]["rows"] == [
            ["Kế toán", 33_000_000],
            ["Kinh doanh", 22_000_000],
        ]
        # Another person's file looks exactly like a missing one.
        stolen = await execute_hr_tool(
            session, other_row, "read_chat_file", {"file_id": info["id"]}
        )
        assert "error" in stolen and "untrusted_content" not in stolen

        context = await queue_worker.attachment_context(
            session, owner.id, [{"chat_file_id": info["id"]}]
        )
        assert "luong.xlsx" in context and "<untrusted_file_content>" in context
        assert (
            await queue_worker.attachment_context(session, other.id, [{"chat_file_id": info["id"]}])
            == ""
        )

        row.expires_at = datetime.now(UTC) - timedelta(minutes=1)
        await session.commit()
        expired = await execute_hr_tool(
            session, owner_row, "read_chat_file", {"file_id": info["id"]}
        )
        assert "error" in expired

        audit = (
            await session.scalars(select(AuditLog).where(AuditLog.object_id == info["id"]))
        ).all()
        assert [log.action for log in audit] == ["chat_file_received"]
        assert "Kinh doanh" not in str(audit[0].metadata_json)
    await engine.dispose()
