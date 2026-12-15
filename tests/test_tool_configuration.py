from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from apps.core.app.api.llm_config import LLMProfileUpdate
from apps.core.app.api.tool_config import LeaveAutoApprovalUpdate, _extract_reference_text
from apps.core.app.services.tool_configuration import get_leave_auto_approval_config


class FakeSettingsSession:
    def __init__(self, value=None):
        self.value = value

    async def get(self, _model, _key):
        return SimpleNamespace(value=self.value) if self.value is not None else None


@pytest.mark.asyncio
async def test_leave_auto_approval_defaults_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GMAIL_LEAVE_AUTO_APPROVE_ENABLED", raising=False)
    monkeypatch.delenv("GMAIL_LEAVE_AUTO_APPROVE_MAX_DAYS", raising=False)

    result = await get_leave_auto_approval_config(FakeSettingsSession())

    assert result == {"enabled": False, "max_days": 0, "source": "default"}


@pytest.mark.asyncio
async def test_dashboard_config_overrides_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GMAIL_LEAVE_AUTO_APPROVE_ENABLED", "true")
    monkeypatch.setenv("GMAIL_LEAVE_AUTO_APPROVE_MAX_DAYS", "10")

    result = await get_leave_auto_approval_config(
        FakeSettingsSession({"enabled": False, "max_days": 0})
    )

    assert result == {"enabled": False, "max_days": 0, "source": "database"}


@pytest.mark.asyncio
async def test_invalid_environment_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GMAIL_LEAVE_AUTO_APPROVE_ENABLED", "true")
    monkeypatch.setenv("GMAIL_LEAVE_AUTO_APPROVE_MAX_DAYS", "not-a-number")

    result = await get_leave_auto_approval_config(FakeSettingsSession())

    assert result == {"enabled": False, "max_days": 0, "source": "environment"}


def test_enabled_leave_approval_requires_positive_day_limit() -> None:
    with pytest.raises(ValueError, match="số ngày tối đa"):
        LeaveAutoApprovalUpdate(enabled=True, max_days=0)


def test_reference_text_upload_accepts_utf8_markdown() -> None:
    assert _extract_reference_text(b"Quy trinh nhan su", "policy.md") == "Quy trinh nhan su"


def test_reference_text_upload_rejects_unknown_extension() -> None:
    with pytest.raises(HTTPException) as error:
        _extract_reference_text(b"content", "policy.sql")

    assert error.value.status_code == 415


def test_reference_text_upload_rejects_empty_content() -> None:
    with pytest.raises(HTTPException, match="Không trích xuất được văn bản"):
        _extract_reference_text(b"  \x00\n", "policy.txt")


def test_llm_profile_rejects_credentials_embedded_in_endpoint() -> None:
    with pytest.raises(ValueError, match="Không đặt thông tin xác thực"):
        LLMProfileUpdate(
            provider="openai_compat",
            model="qwen",
            base_url="https://user:password@example.com/v1",
            data_policy="allow_cloud",
        )


def test_llm_profile_requires_valid_http_endpoint() -> None:
    with pytest.raises(ValueError, match="URL http"):
        LLMProfileUpdate(
            provider="openai_compat",
            model="qwen",
            base_url="file:///tmp/config",
            data_policy="local_only",
        )


def test_llm_profile_does_not_mark_public_endpoint_local_only() -> None:
    with pytest.raises(ValueError, match="endpoint nội bộ"):
        LLMProfileUpdate(
            provider="openai_compat",
            model="qwen",
            base_url="https://api.example.com/v1",
            data_policy="local_only",
        )


def test_llm_profile_accepts_private_lan_endpoint() -> None:
    profile = LLMProfileUpdate(
        provider="openai_compat",
        model="qwen",
        base_url="http://100.127.77.5:8080/v1",
        data_policy="local_only",
    )

    assert profile.data_policy == "local_only"
