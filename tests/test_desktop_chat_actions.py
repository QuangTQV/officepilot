import hashlib
import os
import subprocess
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException

from apps.agent_runtime import action_tools
from apps.core.app.config import get_settings
from apps.core.app.services import desktop_client
from apps.desktop_agent import service


@pytest.fixture(autouse=True)
def secrets(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("APP_SECRET_KEY", "k" * 48)
    monkeypatch.setenv("FIELD_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("INTERNAL_TOKEN", "t" * 40)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_output_names_must_be_plain_file_names():
    assert action_tools._output_name(" bang-luong-moi.xlsx ", ".xlsx") == "bang-luong-moi.xlsx"
    for bad in ("../x.xlsx", "a/b.xlsx", "x.pdf", ".hidden.xlsx", "a:b.xlsx"):
        with pytest.raises(ValueError):
            action_tools._output_name(bad, ".xlsx")


async def test_spreadsheet_edits_reject_formulas_and_repeated_cells():
    base = {"source_path": "D:/HR_AI/workspace/a.xlsx", "output_name": "b.xlsx"}
    formula = await action_tools._edit_spreadsheet(
        None, None, {**base, "edits": [{"sheet": "S", "cell": "A1", "value": "=1+1"}]}, None, None
    )
    assert "công thức" in formula["error"]
    repeated = await action_tools._edit_spreadsheet(
        None,
        None,
        {
            **base,
            "edits": [
                {"sheet": "S", "cell": "a1", "value": 1},
                {"sheet": "S", "cell": "A1", "value": 2},
            ],
        },
        None,
        None,
    )
    assert "hai lần" in repeated["error"]


async def test_pdf_operations_need_their_parameters():
    base = {"input_paths": ["D:/HR_AI/workspace/a.pdf"], "output_name": "out.pdf"}
    rotate = await action_tools._transform_pdf(
        None, None, {**base, "operation": "rotate"}, None, None
    )
    assert "độ" in rotate["error"]
    extract = await action_tools._transform_pdf(
        None, None, {**base, "operation": "extract_pages"}, None, None
    )
    assert "trang" in extract["error"]
    merge = await action_tools._transform_pdf(
        None, None, {**base, "operation": "merge"}, None, None
    )
    assert "hai file" in merge["error"]


async def test_print_needs_a_known_printer(monkeypatch):
    digest = "a" * 64

    def fake(printers):
        async def call(endpoint, body=None, *, timeout=60):
            if endpoint == "/print/inspect":
                return {"sha256": digest, "name": "hd.pdf"}
            return {"printers": printers}

        return call

    args = {"path": "D:/HR_AI/contracts/hd.pdf"}
    monkeypatch.setattr(desktop_client, "desktop_call", fake([]))
    assert "chưa kết nối" in (await action_tools._print_document(None, None, args, None, None))[
        "error"
    ]
    monkeypatch.setattr(desktop_client, "desktop_call", fake(["P1", "P2"]))
    asked = await action_tools._print_document(None, None, args, None, None)
    assert asked["needs_printer"] and asked["printers"] == ["P1", "P2"]
    unknown = await action_tools._print_document(
        None, None, {**args, "printer_name": "P9"}, None, None
    )
    assert "P9" in unknown["error"]


async def test_desktop_errors_become_short_vietnamese_messages(monkeypatch):
    monkeypatch.setattr(
        desktop_client, "desktop_call", AsyncMock(side_effect=desktop_client.DesktopError("X"))
    )
    assert await action_tools._list_printers() == {"error": "X"}


def test_cups_printers_are_listed_and_printed_with_lp(tmp_path: Path, monkeypatch):
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        if command[0].endswith("lpstat"):
            return SimpleNamespace(returncode=0, stdout="Office_HP\nLabel\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="request id is Office_HP-1", stderr="")

    monkeypatch.setattr(service, "_windows_printers", lambda: None)
    monkeypatch.setattr(service.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(service.subprocess, "run", run)
    assert service._printers() == {"Office_HP", "Label"}

    root = tmp_path / "root"
    folder = root / "HR_AI" / "documents"
    folder.mkdir(parents=True)
    pdf = folder / "giay.pdf"
    pdf.write_bytes(b"%PDF-1.4 test")
    monkeypatch.setattr(service, "_runtime_root", root)
    monkeypatch.setattr(service, "TOKEN", "test-token")
    import asyncio

    result = asyncio.run(
        service.send_to_printer(
            service.PrintRequest(
                path=str(pdf),
                printer_name="Office_HP",
                copies=2,
                expected_sha256=hashlib.sha256(pdf.read_bytes()).hexdigest(),
            ),
            "test-token",
        )
    )
    assert result
    lp = [c for c in calls if c[0].endswith("lp")][0]
    assert lp[:5] == ["/usr/bin/lp", "-d", "Office_HP", "-n", "2"]
    assert lp[-1] == str(pdf)

    with pytest.raises(HTTPException) as changed:
        asyncio.run(
            service.send_to_printer(
                service.PrintRequest(
                    path=str(pdf), printer_name="Office_HP", expected_sha256="b" * 64
                ),
                "test-token",
            )
        )
    assert changed.value.status_code == 409


def test_cups_without_printers_returns_empty(monkeypatch):
    monkeypatch.setattr(service.shutil, "which", lambda name: "/usr/bin/lpstat")
    monkeypatch.setattr(
        service.subprocess,
        "run",
        lambda *a, **k: subprocess.CompletedProcess(a, 1, stdout="", stderr="no destinations"),
    )
    assert service._cups_printers() == set()


DATABASE_URL = os.getenv("OFFICEPILOT_TEST_DATABASE_URL")


@pytest.mark.skipif(not DATABASE_URL, reason="needs a migrated throwaway PostgreSQL database")
async def test_desktop_actions_run_only_the_confirmed_payload(monkeypatch):
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from apps.core.app.models.actions import AgentAction
    from apps.core.app.models.hr import Employee, Role, User
    from apps.core.app.rbac.seed import seed_rbac
    from apps.core.app.services import agent_actions

    engine = create_async_engine(DATABASE_URL)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    tag = uuid.uuid4().hex[:6].upper()
    base = int(uuid.uuid4().int % 10**9) + 2 * 10**9
    calls = []

    async def call(endpoint, body=None, *, timeout=60):
        calls.append((endpoint, body))
        if endpoint == "/print/inspect":
            return {"sha256": "c" * 64, "name": "hd.pdf"}
        if endpoint == "/print/printers":
            return {"printers": ["Office_HP"]}
        return {"path": "D:/HR_AI/workspace/out.xlsx", "ok": True}

    monkeypatch.setattr(desktop_client, "desktop_call", call)
    async with factory() as session:
        await seed_rbac(session)
        roles = {r.code: r for r in (await session.scalars(select(Role))).all()}
        emp = Employee(employee_code=f"D-{tag}", full_name="Nhân viên", status="active")
        session.add(emp)
        await session.flush()
        admin = User(role_id=roles["ceo"].id, telegram_user_id=base)
        staff = User(role_id=roles["employee"].id, employee_id=emp.id, telegram_user_id=base + 1)
        session.add_all([admin, staff])
        await session.commit()

        denied = await action_tools.execute_action_tool(
            session,
            staff,
            "edit_spreadsheet",
            {
                "source_path": "D:/HR_AI/workspace/a.xlsx",
                "output_name": "out.xlsx",
                "edits": [{"sheet": "S", "cell": "A1", "value": 1}],
            },
            platform="telegram",
            platform_user_id=base + 1,
        )
        assert "error" in denied

        drafted = await action_tools.execute_action_tool(
            session,
            admin,
            "edit_spreadsheet",
            {
                "source_path": "D:/HR_AI/workspace/a.xlsx",
                "output_name": "out.xlsx",
                "edits": [{"sheet": "S", "cell": "b2", "value": "mới"}],
            },
            platform="telegram",
            platform_user_id=base,
        )
        assert "confirm_command" in drafted, drafted
        code = drafted["confirm_command"].split()[-1]
        await session.commit()
        # Only the read that describes the rows runs before confirmation; nothing is written.
        assert [endpoint for endpoint, _ in calls] == ["/office/read"]

        item, message = await agent_actions.confirm_action(
            session, admin, "telegram", base, code
        )
        await session.commit()
        assert item.status == "done" and "out.xlsx" in message
        endpoint, body = calls[-1]
        assert endpoint == "/office/xlsx/edit"
        assert body["edits"] == [{"sheet": "S", "cell": "B2", "value": "mới"}]
        with pytest.raises((agent_actions.ActionError, agent_actions.ActionNotFound)):
            await agent_actions.confirm_action(session, admin, "telegram", base, code)

        printed = await action_tools.execute_action_tool(
            session,
            admin,
            "print_document",
            {"path": "D:/HR_AI/contracts/hd.pdf", "copies": 2},
            platform="telegram",
            platform_user_id=base,
        )
        print_code = printed["confirm_command"].split()[-1]
        await session.commit()
        item, message = await agent_actions.confirm_action(
            session, admin, "telegram", base, print_code
        )
        await session.commit()
        endpoint, body = calls[-1]
        assert endpoint == "/print/send"
        assert body == {
            "path": "D:/HR_AI/contracts/hd.pdf",
            "printer_name": "Office_HP",
            "copies": 2,
            "expected_sha256": "c" * 64,
        }
        assert "Office_HP" in message

        async def broken(endpoint, body=None, *, timeout=60):
            raise desktop_client.DesktopError("Máy HR chưa bật Desktop Agent.")

        pdf = await action_tools.execute_action_tool(
            session,
            admin,
            "transform_pdf",
            {
                "operation": "rotate",
                "input_paths": ["D:/HR_AI/workspace/a.pdf"],
                "output_name": "xoay.pdf",
                "rotation": 90,
            },
            platform="telegram",
            platform_user_id=base,
        )
        pdf_code = pdf["confirm_command"].split()[-1]
        await session.commit()
        monkeypatch.setattr(desktop_client, "desktop_call", broken)
        with pytest.raises(agent_actions.ActionError, match="Desktop Agent"):
            await agent_actions.confirm_action(session, admin, "telegram", base, pdf_code)
        await session.commit()
        failed = await session.scalar(
            select(AgentAction).where(AgentAction.kind == "pdf_transform").order_by(
                AgentAction.created_at.desc()
            )
        )
        assert failed.status == "failed"
    await engine.dispose()
