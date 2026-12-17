import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

MAX_DISCORD_SNOWFLAKE = 9_223_372_036_854_775_807


def parse_discord_snowflake(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("Discord ID phải là chuỗi chữ số dương hợp lệ")
    if isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            return None
        if not cleaned.isdigit():
            raise ValueError("Discord ID chỉ được chứa chữ số")
        parsed = int(cleaned)
    elif isinstance(value, int):
        parsed = value
    else:
        raise ValueError("Discord ID phải là chuỗi chữ số dương hợp lệ")
    if parsed <= 0 or parsed > MAX_DISCORD_SNOWFLAKE:
        raise ValueError("Discord ID nằm ngoài phạm vi 64-bit Snowflake")
    return parsed


class RoleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    code: str
    name: str
    description: str | None


class PermissionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    code: str
    description: str
    scope_type: str
    risk_level: str


class RolePermissionEntry(BaseModel):
    permission_code: str
    scope: str


class RolePermissionUpdate(BaseModel):
    permissions: list[RolePermissionEntry]


class UserCreate(BaseModel):
    dashboard_username: str = Field(min_length=3, max_length=120, pattern=r"^[A-Za-z0-9._-]+$")
    password: str = Field(min_length=12, max_length=1024)
    role_id: uuid.UUID
    employee_id: uuid.UUID | None = None
    discord_user_id: int | None = None
    overwrite_discord: bool = False

    @field_validator("discord_user_id", mode="before")
    @classmethod
    def validate_discord_user_id(cls, value: Any) -> int | None:
        return parse_discord_snowflake(value)


class UserDiscordUpdate(BaseModel):
    discord_user_id: int | None = None
    overwrite_discord: bool = False

    @field_validator("discord_user_id", mode="before")
    @classmethod
    def validate_discord_user_id(cls, value: Any) -> int | None:
        return parse_discord_snowflake(value)


class UserResponse(BaseModel):
    id: uuid.UUID
    dashboard_username: str | None
    employee_id: uuid.UUID | None
    discord_user_id: str | None = None
    reassigned_from: str | None = None
    role_id: uuid.UUID | None
    role_code: str | None
    is_active: bool


class UserRoleUpdate(BaseModel):
    role_id: uuid.UUID


class UserStatusUpdate(BaseModel):
    is_active: bool


class UserScopeDepartmentUpdate(BaseModel):
    department_ids: list[uuid.UUID]


class PermissionOverrideUpdate(BaseModel):
    permission_code: str
    effect: str
    scope: str
    expires_at: datetime | None = None


class EffectivePermission(BaseModel):
    permission_code: str
    allowed: bool
    reason: str
    effective_scope: str | None
