from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import HTTPException

from apps.core.app.api import operations
from apps.core.app.models.operations import SystemSetting
from apps.desktop_agent import service
from apps.desktop_agent.config import (
    DEFAULT_DESKTOP_AGENT_ROOT,
    load_desktop_enabled,
    load_sandbox_root_str,
    save_desktop_enabled,
    save_sandbox_root,
    validate_sandbox_root,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("D:/HR_Agent_Box/", "D:/HR_Agent_Box"),
        (r"C:\TestMachine\HR_Box\\", "C:/TestMachine/HR_Box"),
        ("/tmp/hr-agent-box/", "/tmp/hr-agent-box"),
        ("/Users/tester/hr_box", "/Users/tester/hr_box"),
    ],
)
def test_validate_sandbox_root_accepts_windows_and_posix_subdirs(raw: str, expected: str) -> None:
    assert validate_sandbox_root(raw) == expected


@pytest.mark.parametrize(
    "bad_path",
    [
        "",
        "   ",
        "HR_Agent_Box",
        "../HR_Agent_Box",
        "D:/",
        "D:\\",
        "/",
        "D:/HR_Agent_Box/../other",
        "C:/Windows/Temp",
        "C:/Program Files/HR",
        "/etc/hr-box",
        "/System/Volumes/Data",
        "D:/secrets/box",
        "/tmp/chrome_profile/box",
        "/tmp/.ssh",
    ],
)
def test_validate_sandbox_root_rejects_unsafe_paths(bad_path: str) -> None:
    with pytest.raises(ValueError):
        validate_sandbox_root(bad_path)


def test_load_sandbox_root_precedence_env_over_yaml_over_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DESKTOP_AGENT_ROOT", raising=False)
    cfg = tmp_path / "desktop_agent.yaml"
    assert load_sandbox_root_str(cfg) == DEFAULT_DESKTOP_AGENT_ROOT

    saved = save_sandbox_root("/tmp/yaml-hr-box/", cfg)
    assert saved == "/tmp/yaml-hr-box"
    assert load_sandbox_root_str(cfg) == "/tmp/yaml-hr-box"

    monkeypatch.setenv("DESKTOP_AGENT_ROOT", "E:\\EnvBox\\HR")
    assert load_sandbox_root_str(cfg) == "E:/EnvBox/HR"


def test_desktop_enabled_setting_persists_without_overwriting_other_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DESKTOP_AGENT_ROOT", raising=False)
    cfg = tmp_path / "desktop_agent.yaml"
    save_sandbox_root("/tmp/hr-box", cfg)

    assert load_desktop_enabled(cfg) is True
    save_desktop_enabled(False, cfg)

    assert load_desktop_enabled(cfg) is False
    assert load_sandbox_root_str(cfg) == "/tmp/hr-box"


@pytest.mark.asyncio
async def test_desktop_agent_runtime_root_switch_isolates_file_ops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    box_a = tmp_path / "box_a"
    box_b = tmp_path / "box_b"
    box_a.mkdir()
    box_b.mkdir()
    cfg = tmp_path / "desktop_agent.yaml"
    monkeypatch.setenv("DESKTOP_AGENT_CONFIG_FILE", str(cfg))
    monkeypatch.delenv("DESKTOP_AGENT_ROOT", raising=False)
    monkeypatch.setattr(service, "TOKEN", "desktop-test-token")
    service.reset_runtime_root()

    headers = {"X-Internal-Token": "desktop-test-token"}
    transport = httpx.ASGITransport(app=service.app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            unauthorized = await client.get("/config/sandbox-root")
            assert unauthorized.status_code == 401

            bad = await client.put(
                "/config/sandbox-root", headers=headers, json={"path": "D:/", "persist": True}
            )
            assert bad.status_code == 422

            set_a = await client.put(
                "/config/sandbox-root",
                headers=headers,
                json={"path": str(box_a), "persist": True},
            )
            assert set_a.status_code == 200
            assert load_sandbox_root_str(cfg) == str(box_a)

            write_a = await client.post(
                "/fs/write",
                headers=headers,
                json={"path": "notes/welcome.txt", "content": "Xin chao box A"},
            )
            assert write_a.status_code == 200
            assert (box_a / "notes" / "welcome.txt").read_text(encoding="utf-8") == "Xin chao box A"

            outside = await client.post(
                "/fs/read",
                headers=headers,
                json={"path": str(box_b / "other.txt")},
            )
            assert outside.status_code == 400

            set_b = await client.put(
                "/config/sandbox-root",
                headers=headers,
                json={"path": str(box_b), "persist": False},
            )
            assert set_b.status_code == 200

            old_box_rejected = await client.post(
                "/fs/read",
                headers=headers,
                json={"path": str(box_a / "notes" / "welcome.txt")},
            )
            assert old_box_rejected.status_code == 400

            write_b = await client.post(
                "/fs/write",
                headers=headers,
                json={"path": "report.txt", "content": "Box B ok"},
            )
            assert write_b.status_code == 200
            read_b = await client.post("/fs/read", headers=headers, json={"path": "report.txt"})
            assert read_b.status_code == 200
            assert read_b.json()["content"] == "Box B ok"
    finally:
        service.reset_runtime_root()


class _FakeUser:
    def __init__(self) -> None:
        self.id = uuid.uuid4()


class _FakeSession:
    def __init__(self) -> None:
        self.rows: dict[str, SystemSetting] = {}
        self.committed = False

    async def get(self, model: Any, key: Any) -> Any:
        if model is SystemSetting:
            return self.rows.get(str(key))
        return None

    def add(self, obj: Any) -> None:
        if isinstance(obj, SystemSetting):
            self.rows[obj.key] = obj

    async def commit(self) -> None:
        self.committed = True


@pytest.mark.asyncio
async def test_core_settings_api_validates_audits_and_pushes_sandbox_root(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _FakeSession()
    user = _FakeUser()
    audited: list[dict[str, Any]] = []
    pushed: list[str] = []

    async def fake_require_permission(*_a: Any, **_kw: Any) -> None:
        return None

    async def fake_append_audit(_s: Any, **kwargs: Any) -> None:
        audited.append(kwargs)

    async def fake_push(path: str) -> bool:
        pushed.append(path)
        return True

    monkeypatch.setattr(operations, "require_permission", fake_require_permission)
    monkeypatch.setattr(operations, "append_audit", fake_append_audit)
    monkeypatch.setattr(operations, "_push_desktop_sandbox_root", fake_push)

    with pytest.raises(HTTPException) as exc_info:
        await operations.update_system_setting(
            "desktop_agent_root",
            operations.SettingPayload(value={"path": "D:/"}),
            session=session,  # type: ignore[arg-type]
            user=user,  # type: ignore[arg-type]
        )
    assert exc_info.value.status_code == 422
    assert "desktop_agent_root" not in session.rows

    result = await operations.update_system_setting(
        "desktop_agent_root",
        operations.SettingPayload(value={"path": r"C:\QA_Machine\HR_Box\\"}),
        session=session,  # type: ignore[arg-type]
        user=user,  # type: ignore[arg-type]
    )
    assert result == {
        "key": "desktop_agent_root",
        "value": {"path": "C:/QA_Machine/HR_Box"},
        "applied_to_desktop_agent": True,
    }
    assert session.committed is True
    assert pushed == ["C:/QA_Machine/HR_Box"]
    assert audited[-1]["object_id"] == "desktop_agent_root"
    assert audited[-1]["metadata"]["after"] == {"path": "C:/QA_Machine/HR_Box"}

    monkeypatch.setattr(operations, "internal_token_matches", lambda token: token == "ok")
    internal = await operations.get_internal_desktop_config(
        x_internal_token="ok",
        session=session,  # type: ignore[arg-type]
    )
    assert internal == {"desktop_agent_root": "C:/QA_Machine/HR_Box", "source": "database"}
