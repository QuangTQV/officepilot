from __future__ import annotations

from typing import Any

from apps.agent_runtime.loop import SYSTEM_PROMPT
from apps.core.app.config import get_settings
from apps.core.app.db import SessionLocal
from apps.core.app.models.operations import SystemSetting
from apps.core.app.security.crypto import decrypt_field
from apps.core.app.services.workflow_registry import load_workflow_guidance
from packages.llm_gateway import LLMGateway

LLM_PROFILE_SETTING_KEY = "llm_provider_profiles"
AGENT_PROMPT_SETTING_KEY = "agent_system_prompt"


async def load_llm_profile_overrides() -> dict[str, dict[str, Any]]:
    async with SessionLocal() as session:
        row = await session.get(SystemSetting, LLM_PROFILE_SETTING_KEY)
    if row is None or not isinstance(row.value, dict):
        return {}
    key = get_settings().field_encryption_key.get_secret_value()
    profiles: dict[str, dict[str, Any]] = {}
    for name, raw in row.value.get("profiles", {}).items():
        if not isinstance(name, str) or not isinstance(raw, dict):
            continue
        profile = dict(raw)
        encrypted_key = profile.pop("api_key_enc", None)
        if isinstance(encrypted_key, str) and encrypted_key:
            profile["api_key"] = decrypt_field(encrypted_key, key)
        profiles[name] = profile
    return profiles


def create_llm_gateway() -> LLMGateway:
    settings = get_settings()
    return LLMGateway(
        settings.llm_config_file,
        sensitive_data_local_only=settings.sensitive_data_local_only,
        profile_overrides_loader=load_llm_profile_overrides,
    )


async def load_agent_system_prompt() -> str:
    async with SessionLocal() as session:
        row = await session.get(SystemSetting, AGENT_PROMPT_SETTING_KEY)
        prompt = (
            row.value["content"]
            if row and isinstance(row.value, dict) and isinstance(row.value.get("content"), str)
            else SYSTEM_PROMPT
        )
        workflow_guidance = await load_workflow_guidance(session)
    return f"{prompt}{workflow_guidance}"
