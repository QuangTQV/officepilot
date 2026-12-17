import os
import uuid
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from docx import Document
from fastapi import HTTPException

from apps.agent_runtime import action_tools, hr_tools
from apps.core.app.api.documents_gen import detect_placeholders
from apps.core.app.config import get_settings
from apps.core.app.services import hr_documents
from apps.core.app.services.docxtpl_service import file_sha256
from apps.core.app.services.tool_catalog import TOOL_INFO


@pytest.fixture(autouse=True)
def secrets(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("APP_SECRET_KEY", "k" * 48)
    monkeypatch.setenv("FIELD_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("INTERNAL_TOKEN", "t" * 40)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _template(path: Path, *lines: str) -> Path:
    doc = Document()
    for line in lines:
        doc.add_paragraph(line)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))
    return path


def _text(path: Path) -> str:
    return "\n".join(p.text for p in Document(str(path)).paragraphs)


def test_document_tools_are_registered_and_need_confirmation():
    names = {tool.name for tool in hr_tools.TOOLS}
    assert {"list_document_templates", "draft_document"} <= names
    assert "draft_document" in hr_tools.CONFIRMING_TOOLS
    assert "list_document_templates" not in hr_tools.CONFIRMING_TOOLS
    assert hr_tools.TOOL_PERMISSIONS["draft_document"] == "documents.generate"
    assert {"list_document_templates", "draft_document"} <= set(TOOL_INFO)


def test_placeholders_are_detected_and_must_be_plain_names(tmp_path: Path):
    good = _template(tmp_path / "good.docx", "Tôi tên {{ full_name }}", "Lý do: {{ reason }}")
    assert detect_placeholders(good) == ["full_name", "reason"]
    bad = _template(tmp_path / "bad.docx", "{{ Người nhận }}")
    with pytest.raises(HTTPException) as caught:
        detect_placeholders(bad)
    assert caught.value.status_code == 422


def test_profile_fields_are_never_asked_from_the_requester():
    template = hr_documents.DocumentTemplate(
        code="X",
        name="X",
        category="other",
        relative_path="x.docx",
        sha256="0" * 64,
        required_placeholders=["full_name", "today", "reason", "last_day"],
        field_labels={"reason": "Lý do nghỉ"},
        audience="self",
    )
    assert hr_documents.requester_fields(template) == ["reason", "last_day"]
    assert hr_documents.field_label(template, "reason") == "Lý do nghỉ"
    assert hr_documents.field_label(template, "last_day") == "last day"


DATABASE_URL = os.getenv("OFFICEPILOT_TEST_DATABASE_URL")


@pytest.mark.skipif(not DATABASE_URL, reason="needs a migrated throwaway PostgreSQL database")
async def test_draft_confirm_and_send_document_on_postgres(monkeypatch, tmp_path: Path):
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from apps.core.app.models.hr import (
        DocumentTemplate,
        Employee,
        GeneratedDocument,
        Role,
        User,
    )
    from apps.core.app.rbac.seed import seed_rbac
    from apps.core.app.services import agent_actions, direct_messages

    monkeypatch.setenv("DESKTOP_AGENT_ROOT", str(tmp_path))
    monkeypatch.setenv("LIBREOFFICE_PATH", str(tmp_path / "no-libreoffice"))
    sent: list[tuple[str, int, str, bytes]] = []

    async def fake_send(http, platform, platform_user_id, file_name, data, caption):
        sent.append((platform, platform_user_id, file_name, data))
        return True

    monkeypatch.setattr(direct_messages, "send_file", fake_send)

    folder = "HR_AI/templates/documents"
    resign = _template(
        tmp_path / folder / "resign.docx",
        "Tôi tên là {{ full_name }}, mã {{ employee_code }}.",
        "Xin nghỉ từ ngày {{ last_day }}. Lý do: {{ reason }}.",
        "Hà Nội, ngày {{ today }}",
    )
    decision = _template(
        tmp_path / folder / "decision.docx", "Chấm dứt HĐLĐ với {{ full_name }} từ {{ end_date }}."
    )

    engine = create_async_engine(DATABASE_URL)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    tag = uuid.uuid4().hex[:6].upper()
    base = int(uuid.uuid4().int % 10**9) + 2 * 10**9
    async with factory() as session:
        await seed_rbac(session)
        roles = {r.code: r for r in (await session.scalars(select(Role))).all()}
        emp = Employee(employee_code=f"D-{tag}", full_name="Nguyễn Mẫu", status="active")
        emp2 = Employee(employee_code=f"E-{tag}", full_name="Trần Khác", status="active")
        session.add_all([emp, emp2])
        await session.flush()
        staff = User(role_id=roles["employee"].id, employee_id=emp.id, telegram_user_id=base)
        hr = User(
            role_id=roles["hr"].id,
            dashboard_username=f"hrd-{tag.lower()}",
            telegram_user_id=base + 1,
        )
        session.add_all([staff, hr])
        for code, path, audience, placeholders in (
            (
                f"RESIGN_{tag}",
                resign,
                "self",
                ["employee_code", "full_name", "last_day", "reason", "today"],
            ),
            (f"END_{tag}", decision, "hr", ["end_date", "full_name"]),
        ):
            session.add(
                DocumentTemplate(
                    code=code,
                    name=f"Mẫu {code}",
                    category="other",
                    relative_path=str(path.relative_to(tmp_path)),
                    sha256=file_sha256(path),
                    required_placeholders=placeholders,
                    field_labels={"last_day": "Ngày nghỉ cuối"},
                    audience=audience,
                )
            )
        await session.commit()

    async def tool(user, name, args, platform_user_id):
        async with factory() as session:
            fresh = await session.get(User, user.id)
            result = await hr_tools.execute_hr_tool(
                session, fresh, name, args, platform="telegram", platform_user_id=platform_user_id
            )
            await session.commit()
            return result

    async def confirm(user, result, platform_user_id):
        code = result["confirm_command"].split()[-1]
        async with factory() as session:
            fresh = await session.get(User, user.id)
            try:
                _item, message = await agent_actions.confirm_action(
                    session, fresh, "telegram", platform_user_id, code
                )
            except (agent_actions.ActionError, agent_actions.ActionNotFound) as exc:
                await session.commit()
                return exc
            await session.commit()
            return message

    # An employee sees only templates meant for themselves.
    listed = await tool(staff, "list_document_templates", {}, base)
    codes = {row["template_code"] for row in listed["templates"]}
    assert f"RESIGN_{tag}" in codes and f"END_{tag}" not in codes
    resign_row = next(r for r in listed["templates"] if r["template_code"] == f"RESIGN_{tag}")
    assert resign_row["fields_to_ask"] == {"last_day": "Ngày nghỉ cuối", "reason": "reason"}

    # Missing, unknown and profile fields are refused before any code is issued.
    missing = await tool(staff, "draft_document", {"template_code": f"RESIGN_{tag}"}, base)
    assert "Ngày nghỉ cuối" in missing["error"]
    spoof = await tool(
        staff,
        "draft_document",
        {"template_code": f"RESIGN_{tag}", "fields": {"full_name": "Giám đốc", "reason": "x"}},
        base,
    )
    assert "full_name" in spoof["error"]
    official = await tool(
        staff,
        "draft_document",
        {"template_code": f"END_{tag}", "fields": {"end_date": "1/1"}},
        base,
    )
    assert "HR" in official["error"]
    other = await tool(
        staff,
        "draft_document",
        {
            "template_code": f"RESIGN_{tag}",
            "employee_code": f"E-{tag}",
            "fields": {"last_day": "31/12/2026", "reason": "Chuyển công tác"},
        },
        base,
    )
    assert "quyền" in other["error"]

    # Nothing is written until the sender confirms; then the file goes to their chat.
    draft = await tool(
        staff,
        "draft_document",
        {
            "template_code": f"resign_{tag}",
            "fields": {"last_day": "31/12/2026", "reason": "Chuyển công tác"},
        },
        base,
    )
    assert draft["status"] == "awaiting_sender_confirmation", draft
    assert not (tmp_path / hr_documents.OUTPUT_FOLDER).exists()
    assert isinstance(await confirm(hr, draft, base + 1), agent_actions.ActionNotFound)
    message = await confirm(staff, draft, base)
    assert "gửi file" in message, message
    assert len(sent) == 1 and sent[0][:2] == ("telegram", base)
    async with factory() as session:
        record = await session.scalar(
            select(GeneratedDocument).where(GeneratedDocument.employee_id == emp.id)
        )
        body = _text(Path(record.output_docx_path))
    assert f"Tôi tên là Nguyễn Mẫu, mã D-{tag}." in body
    assert "Xin nghỉ từ ngày 31/12/2026. Lý do: Chuyển công tác." in body
    assert isinstance(await confirm(staff, draft, base), agent_actions.ActionNotFound)

    # HR may draft an official paper for another employee.
    hr_draft = await tool(
        hr,
        "draft_document",
        {
            "template_code": f"END_{tag}",
            "employee_code": f"E-{tag}",
            "fields": {"end_date": "15/01/2027"},
        },
        base + 1,
    )
    assert hr_draft["status"] == "awaiting_sender_confirmation", hr_draft

    # A template changed after drafting is not used.
    decision.write_bytes(decision.read_bytes() + b"\0")
    stale = await confirm(hr, hr_draft, base + 1)
    assert isinstance(stale, agent_actions.ActionError)
    assert len(sent) == 1
    await engine.dispose()


def test_action_tools_module_exports_document_tools():
    assert action_tools.DRAFT_DOCUMENT.name == "draft_document"
