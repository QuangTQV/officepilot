import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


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


class UserResponse(BaseModel):
    id: uuid.UUID
    dashboard_username: str | None
    employee_id: uuid.UUID | None
    discord_user_id: str | None = None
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
