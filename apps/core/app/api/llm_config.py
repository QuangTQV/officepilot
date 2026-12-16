from __future__ import annotations

import ipaddress
import os
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

import yaml
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, SecretStr, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.api.dependencies import get_current_user, require_permission
from apps.core.app.config import get_settings
from apps.core.app.db import get_db
from apps.core.app.models.hr import Role, User
from apps.core.app.models.operations import SystemSetting
from apps.core.app.security.crypto import EncryptionError, encrypt_field
from apps.core.app.services.audit import append_audit
from apps.core.app.services.llm_runtime import (
    AGENT_PROMPT_SETTING_KEY,
    LLM_PROFILE_SETTING_KEY,
    create_llm_gateway,
)
from packages.llm_gateway.types import Block, ChatRequest, Message

router = APIRouter(prefix="/llm-config", tags=["LLM configuration"])
ProfileProvider = Literal["openai_compat", "anthropic"]


class LLMProfileUpdate(BaseModel):
    provider: ProfileProvider
    model: str = Field(min_length=1, max_length=200)
    base_url: str = Field(min_length=8, max_length=2048)
    data_policy: Literal["local_only", "allow_cloud"]
    context_tokens: int = Field(default=32768, ge=1024, le=1_000_000)
    temperature: float = Field(default=0.1, ge=0, le=2)
    max_tokens: int = Field(default=4096, ge=1, le=100_000)
    timeout_s: int = Field(default=60, ge=1, le=600)
    fallback: list[str] = Field(default_factory=list, max_length=5)
    api_key_header: str = Field(
        default="Authorization", pattern=r"^(Authorization|api-key|x-api-key)$"
    )
    api_key_prefix: str = Field(default="Bearer ", pattern=r"^(|Bearer |Api-Key )$")
    api_key_env: str | None = Field(default=None, pattern=r"^[A-Z][A-Z0-9_]{0,99}$")
    api_key: SecretStr | None = Field(default=None, max_length=4096)
    clear_api_key: bool = False

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, value: str) -> str:
        parsed = urlparse(value.strip())
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("Endpoint cần là URL http:// hoặc https:// hợp lệ")
        if parsed.username or parsed.password:
            raise ValueError("Không đặt thông tin xác thực trong URL")
        return value.strip().rstrip("/")

    @model_validator(mode="after")
    def validate_local_policy(self) -> LLMProfileUpdate:
        if self.data_policy != "local_only":
            return self
        if self.provider == "anthropic":
            raise ValueError("Anthropic là dịch vụ đám mây; không thể gắn nhãn local_only")
        host = urlparse(self.base_url).hostname or ""
        local_host = host.casefold() in {
            "localhost",
            "host.docker.internal",
        } or host.casefold().endswith((".local", ".lan", ".internal", ".home"))
        try:
            address = ipaddress.ip_address(host)
            local_host = (
                local_host or address.is_private or address.is_loopback or address.is_link_local
            )
            local_host = local_host or address in ipaddress.ip_network("100.64.0.0/10")
        except ValueError:
            pass
        if not local_host:
            raise ValueError(
                "local_only yêu cầu endpoint nội bộ; endpoint công khai phải dùng allow_cloud"
            )
        return self


class AgentPromptUpdate(BaseModel):
    content: str = Field(min_length=100, max_length=20_000)


class EmbeddingProfileUpdate(BaseModel):
    provider: Literal["sentence_transformers", "azure_openai"]
    model: str = Field(min_length=1, max_length=300)
    endpoint: str | None = Field(default=None, max_length=2048)
    deployment: str | None = Field(default=None, max_length=200)
    dimensions: int = Field(ge=1, le=4096)
    batch_size: int = Field(ge=1, le=128)
    timeout_s: int = Field(ge=1, le=600)
    data_policy: Literal["local_only", "allow_cloud"] = "local_only"
    api_key_env: str | None = Field(default=None, pattern=r"^[A-Z][A-Z0-9_]{0,99}$")
    api_key: SecretStr | None = Field(default=None, max_length=4096)
    clear_api_key: bool = False

    @field_validator("endpoint")
    @classmethod
    def validate_embedding_endpoint(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        parsed = urlparse(value.strip())
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username:
            raise ValueError("Endpoint cần là URL http(s) hợp lệ, không chứa thông tin đăng nhập")
        return value.strip().rstrip("/")


async def _require_superadmin(session: AsyncSession, user: User) -> None:
    await require_permission(session, user, "system.llm.manage")
    role_code = await session.scalar(select(Role.code).where(Role.id == user.role_id))
    if role_code != "superadmin":
        await append_audit(
            session,
            actor_user_id=user.id,
            action="authorization_denied",
            object_type="llm_configuration",
            metadata={"required_role": "superadmin", "permission": "system.llm.manage"},
            ip_or_channel="dashboard",
        )
        await session.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Chỉ Superadmin được cấu hình LLM")


def _read_base_profiles() -> dict[str, dict[str, Any]]:
    config_path = Path(get_settings().llm_config_file)
    try:
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Không đọc được cấu hình LLM"
        ) from exc
    profiles = raw.get("profiles", {})
    if not isinstance(profiles, dict):
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Cấu hình profile LLM không hợp lệ"
        )
    return profiles


def _stored_profiles(row: SystemSetting | None) -> dict[str, dict[str, Any]]:
    if row is None or not isinstance(row.value, dict):
        return {}
    value = row.value.get("profiles", {})
    return value if isinstance(value, dict) else {}


@router.get("/profiles")
async def list_llm_profiles(
    session: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
) -> list[dict[str, Any]]:
    await _require_superadmin(session, user)
    base_profiles = _read_base_profiles()
    row = await session.get(SystemSetting, LLM_PROFILE_SETTING_KEY)
    stored = _stored_profiles(row)
    response = []
    for name, base in base_profiles.items():
        if name == "embedding" or not isinstance(base, dict):
            continue
        override = stored.get(name, {})
        effective = {**base, **{k: v for k, v in override.items() if k != "api_key_enc"}}
        base_url_env = effective.get("base_url_env")
        model_env = effective.get("model_env")
        effective_base_url = (
            os.getenv(str(base_url_env), "") if base_url_env else ""
        ) or effective.get("base_url", "")
        effective_model = (
            (os.getenv(str(model_env), "") if model_env else "")
            or effective.get("model")
            or os.getenv("LLM_MODEL", "")
        )
        key_env = effective.get("api_key_env")
        key_configured = bool(override.get("api_key_enc")) or bool(
            key_env and os.getenv(str(key_env), "")
        )
        response.append(
            {
                "name": name,
                "provider": effective.get("provider", "openai_compat"),
                "model": effective_model,
                "base_url": effective_base_url,
                "data_policy": effective.get("data_policy", "local_only"),
                "context_tokens": effective.get("context_tokens", 32768),
                "temperature": effective.get("temperature", 0.1),
                "max_tokens": effective.get("max_tokens", 4096),
                "timeout_s": effective.get("timeout_s", 60),
                "fallback": effective.get("fallback", []),
                "api_key_header": effective.get("api_key_header", "Authorization"),
                "api_key_prefix": effective.get("api_key_prefix", "Bearer "),
                "api_key_env": effective.get("api_key_env"),
                "api_key_configured": key_configured,
                "api_key_source": "database"
                if override.get("api_key_enc")
                else "environment"
                if key_configured
                else "missing",
                "source": "database" if name in stored else "file",
            }
        )
    await session.commit()
    return response


@router.get("/embedding")
async def get_embedding_profile(
    session: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
):
    await _require_superadmin(session, user)
    base = _read_base_profiles().get("embedding", {})
    row = await session.get(SystemSetting, LLM_PROFILE_SETTING_KEY)
    override = _stored_profiles(row).get("embedding", {})
    effective = {**base, **{k: v for k, v in override.items() if k != "api_key_enc"}}
    env_key = effective.get("api_key_env", "AZURE_OPENAI_API_KEY")
    result = {
        **effective,
        "api_key_configured": bool(override.get("api_key_enc"))
        or bool(os.getenv(str(env_key), "")),
        "api_key_source": "database"
        if override.get("api_key_enc")
        else "environment"
        if os.getenv(str(env_key), "")
        else "missing",
        "source": "database" if override else "file",
    }
    result.pop("api_key_enc", None)
    await session.commit()
    return result


@router.put("/embedding")
async def update_embedding_profile(
    payload: EmbeddingProfileUpdate,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    await _require_superadmin(session, user)
    if payload.provider == "azure_openai" and (not payload.endpoint or not payload.deployment):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Azure cần endpoint và deployment"
        )
    if payload.data_policy == "local_only" and payload.provider == "azure_openai":
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Azure OpenAI là dịch vụ đám mây"
        )
    row = await session.get(SystemSetting, LLM_PROFILE_SETTING_KEY)
    profiles = {
        key: dict(value) for key, value in _stored_profiles(row).items() if isinstance(value, dict)
    }
    previous = profiles.get("embedding", {})
    value = payload.model_dump(exclude={"api_key", "clear_api_key"})
    value["endpoint_env"] = None
    value["deployment_env"] = None
    key_value = payload.api_key.get_secret_value() if payload.api_key else ""
    if key_value:
        try:
            value["api_key_enc"] = encrypt_field(
                key_value, get_settings().field_encryption_key.get_secret_value()
            )
        except EncryptionError as exc:
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE, "Chưa cấu hình khóa mã hóa"
            ) from exc
    elif payload.clear_api_key:
        value.pop("api_key_enc", None)
    elif previous.get("api_key_enc"):
        value["api_key_enc"] = previous["api_key_enc"]
    profiles["embedding"] = value
    setting_value = {"profiles": profiles}
    if row is None:
        session.add(
            SystemSetting(key=LLM_PROFILE_SETTING_KEY, value=setting_value, updated_by=user.id)
        )
    else:
        row.value = setting_value
        row.updated_by = user.id
    await append_audit(
        session,
        actor_user_id=user.id,
        action="llm_embedding_profile_changed",
        object_type="llm_profile",
        object_id="embedding",
        metadata={
            "provider": payload.provider,
            "model": payload.model,
            "dimensions": payload.dimensions,
            "data_policy": payload.data_policy,
            "credential_changed": bool(key_value or payload.clear_api_key),
        },
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {"status": "saved", "source": "database"}


class VisionPolicyUpdate(BaseModel):
    images_allow_cloud: bool


@router.get("/vision-policy")
async def get_vision_policy_config(
    session: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
):
    await _require_superadmin(session, user)
    from apps.core.app.services.tool_configuration import get_vision_policy

    policy = await get_vision_policy(session)
    await session.commit()
    return policy


@router.put("/vision-policy")
async def update_vision_policy(
    payload: VisionPolicyUpdate,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Allow images (and the conversation sent with them) to reach a cloud vision model."""
    await _require_superadmin(session, user)
    from apps.core.app.services.tool_configuration import VISION_POLICY_KEY

    value = {"images_allow_cloud": payload.images_allow_cloud}
    row = await session.get(SystemSetting, VISION_POLICY_KEY)
    if row is None:
        session.add(SystemSetting(key=VISION_POLICY_KEY, value=value, updated_by=user.id))
    else:
        row.value = value
        row.updated_by = user.id
    await append_audit(
        session,
        actor_user_id=user.id,
        action="llm_vision_policy_changed",
        object_type="system_setting",
        object_id=VISION_POLICY_KEY,
        metadata=value,
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {**value, "source": "database"}


@router.get("/agent-prompt")
async def get_agent_prompt(
    session: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
):
    await _require_superadmin(session, user)
    from apps.agent_runtime.loop import SYSTEM_PROMPT

    row = await session.get(SystemSetting, AGENT_PROMPT_SETTING_KEY)
    content = (
        row.value.get("content", SYSTEM_PROMPT)
        if row and isinstance(row.value, dict)
        else SYSTEM_PROMPT
    )
    await session.commit()
    return {"content": content, "source": "database" if row else "built_in"}


@router.put("/agent-prompt")
async def update_agent_prompt(
    payload: AgentPromptUpdate,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    await _require_superadmin(session, user)
    row = await session.get(SystemSetting, AGENT_PROMPT_SETTING_KEY)
    content = payload.content.strip()
    if row is None:
        session.add(
            SystemSetting(
                key=AGENT_PROMPT_SETTING_KEY, value={"content": content}, updated_by=user.id
            )
        )
    else:
        row.value = {"content": content}
        row.updated_by = user.id
    await append_audit(
        session,
        actor_user_id=user.id,
        action="agent_system_prompt_changed",
        object_type="llm_prompt",
        object_id="agent_main",
        metadata={"characters": len(content)},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {"source": "database", "status": "saved"}


@router.put("/profiles/{profile_name}")
async def update_llm_profile(
    profile_name: str,
    payload: LLMProfileUpdate,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    await _require_superadmin(session, user)
    base_profiles = _read_base_profiles()
    if profile_name not in base_profiles or profile_name == "embedding":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy profile chat")
    if profile_name in payload.fallback:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Profile không thể fallback vào chính nó"
        )
    if any(name not in base_profiles or name == "embedding" for name in payload.fallback):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Profile fallback không hợp lệ")
    if payload.data_policy == "local_only" and payload.provider == "anthropic":
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Anthropic là dịch vụ đám mây; hãy chọn allow_cloud hoặc provider nội bộ.",
        )

    row = await session.get(SystemSetting, LLM_PROFILE_SETTING_KEY)
    before_profiles = _stored_profiles(row)
    profiles = {
        key: dict(value) for key, value in before_profiles.items() if isinstance(value, dict)
    }
    previous = dict(profiles.get(profile_name, {}))
    effective = payload.model_dump(exclude={"api_key", "clear_api_key"})
    api_key = payload.api_key.get_secret_value() if payload.api_key is not None else ""
    # Dashboard values intentionally supersede YAML's optional environment overrides.
    effective["base_url_env"] = None
    effective["model_env"] = None
    if api_key:
        try:
            effective["api_key_enc"] = encrypt_field(
                api_key, get_settings().field_encryption_key.get_secret_value()
            )
        except EncryptionError as exc:
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE, "Chưa cấu hình khóa mã hóa"
            ) from exc
    elif payload.clear_api_key:
        effective.pop("api_key_enc", None)
    elif previous.get("api_key_enc"):
        effective["api_key_enc"] = previous["api_key_enc"]
    profiles[profile_name] = effective
    setting_value = {"profiles": profiles}
    if row is None:
        row = SystemSetting(key=LLM_PROFILE_SETTING_KEY, value=setting_value, updated_by=user.id)
        session.add(row)
    else:
        row.value = setting_value
        row.updated_by = user.id
    await append_audit(
        session,
        actor_user_id=user.id,
        action="llm_profile_changed",
        object_type="llm_profile",
        object_id=profile_name,
        metadata={
            "before": {key: value for key, value in previous.items() if key != "api_key_enc"},
            "after": {key: value for key, value in effective.items() if key != "api_key_enc"},
            "credential_changed": bool(api_key or payload.clear_api_key),
        },
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {
        "profile": profile_name,
        "source": "database",
        "api_key_configured": bool(effective.get("api_key_enc")),
    }


@router.post("/profiles/{profile_name}/test")
async def test_llm_profile(
    profile_name: str,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    await _require_superadmin(session, user)
    base_profiles = _read_base_profiles()
    if profile_name not in base_profiles or profile_name == "embedding":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy profile chat")
    await session.commit()
    try:
        response = await create_llm_gateway().chat(
            profile_name,
            ChatRequest(
                messages=[
                    Message(
                        role="user",
                        content=[Block(type="text", text="Trả lời đúng một từ: OK")],
                    )
                ],
                temperature=0,
                max_tokens=16,
                timeout_s=30,
                sensitivity="normal",
            ),
        )
    except Exception as exc:
        await append_audit(
            session,
            actor_user_id=user.id,
            action="llm_profile_connection_tested",
            object_type="llm_profile",
            object_id=profile_name,
            metadata={"healthy": False, "error_type": type(exc).__name__},
            ip_or_channel="dashboard",
        )
        await session.commit()
        return {"healthy": False, "detail": f"Kết nối thất bại ({type(exc).__name__})."}
    await append_audit(
        session,
        actor_user_id=user.id,
        action="llm_profile_connection_tested",
        object_type="llm_profile",
        object_id=profile_name,
        metadata={"healthy": True, "model": response.model},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {"healthy": True, "model": response.model, "stop_reason": response.stop_reason}
