from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.config import get_settings
from apps.core.app.db import get_db
from apps.core.app.models.hr import (
    Company,
    Department,
    Employee,
    EmployeeCode,
    EmployeeCompensation,
    EmployeeVehicle,
    LeaveBalance,
    User,
    UserScopeDepartment,
)
from apps.core.app.rbac.authorize import ResourceContext, authorize
from apps.core.app.security.internal import internal_token_matches
from apps.core.app.security.pii import (
    normalize_plate,
    normalize_search_text,
    reveal_field,
    reveal_json_dict,
)
from apps.core.app.services.audit import append_audit

router = APIRouter(prefix="/discord/fast", tags=["discord-fast"])


class DiscordFastIdentity(BaseModel):
    discord_user_id: int = Field(gt=0, le=9_223_372_036_854_775_807)

    @field_validator("discord_user_id", mode="before")
    @classmethod
    def coerce_snowflake(cls, value: Any) -> int:
        if isinstance(value, str):
            stripped = value.strip()
            if stripped.isdigit():
                return int(stripped)
        if isinstance(value, int) and not isinstance(value, bool):
            return value
        raise ValueError("discord_user_id must be a positive 64-bit Snowflake")


class DiscordVehicleQuery(DiscordFastIdentity):
    query: str | None = Field(default=None, max_length=120)


def _require_internal(token: str | None) -> None:
    if not internal_token_matches(token):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Gateway không được xác thực")


async def _resolve_active_discord_user(session: AsyncSession, discord_user_id: int) -> User:
    user = await session.scalar(select(User).where(User.discord_user_id == discord_user_id))
    if user is None or not user.is_active:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Tài khoản Discord chưa được liên kết hoặc không hoạt động.",
        )
    if user.employee_id is not None:
        emp_status = await session.scalar(
            select(Employee.status).where(Employee.id == user.employee_id)
        )
        if emp_status == "terminated":
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, "Tài khoản nhân viên đã ngừng hoạt động."
            )
    return user


@router.post("/myinfo")
async def discord_fast_myinfo(
    payload: DiscordFastIdentity,
    x_internal_token: str | None = Header(default=None),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    _require_internal(x_internal_token)
    user = await _resolve_active_discord_user(session, payload.discord_user_id)
    if user.employee_id is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "Tài khoản chưa gắn với hồ sơ nhân viên nào."
        )
    employee = await session.get(Employee, user.employee_id)
    if employee is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy hồ sơ nhân viên.")
    decision = await authorize(
        session,
        user,
        "hr.profile.read",
        ResourceContext(employee_id=employee.id, department_id=employee.department_id),
        channel="discord_slash",
    )
    if not decision.allowed:
        await session.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Bạn không có quyền xem hồ sơ này.")

    company_name = (
        await session.scalar(select(Company.name).where(Company.id == employee.company_id))
        if employee.company_id
        else None
    )
    department_name = (
        await session.scalar(select(Department.name).where(Department.id == employee.department_id))
        if employee.department_id
        else None
    )
    codes = list(
        (
            await session.scalars(
                select(EmployeeCode)
                .where(EmployeeCode.employee_id == employee.id)
                .order_by(EmployeeCode.created_at)
            )
        ).all()
    )
    current_year = datetime.now(UTC).year
    leave = await session.scalar(
        select(LeaveBalance).where(
            LeaveBalance.employee_id == employee.id, LeaveBalance.year == current_year
        )
    )
    vehicle_count = int(
        await session.scalar(
            select(func.count(EmployeeVehicle.id)).where(
                EmployeeVehicle.employee_id == employee.id,
                EmployeeVehicle.is_active.is_(True),
            )
        )
        or 0
    )

    key = get_settings().field_encryption_key.get_secret_value()
    full_name = reveal_field(employee.full_name_enc, employee.full_name, key) or employee.full_name
    national_id = reveal_field(employee.national_id_enc, None, key)
    phone = reveal_field(employee.phone_enc, employee.phone, key)
    personal_email = reveal_field(employee.personal_email_enc, employee.personal_email, key)
    address = reveal_field(employee.address_enc, employee.address, key)
    permanent_address = reveal_field(employee.permanent_address_enc, None, key)
    temporary_address = reveal_field(employee.temporary_address_enc, None, key)
    emergency_contact_name = reveal_field(employee.emergency_contact_name_enc, None, key)
    emergency_contact_phone = reveal_field(employee.emergency_contact_phone_enc, None, key)

    compensation_payload: dict[str, Any] | None = None
    salary_decision = await authorize(
        session,
        user,
        "hr.salary.read",
        ResourceContext(employee_id=employee.id, department_id=employee.department_id),
        channel="discord_slash",
    )
    if salary_decision.allowed:
        comp = await session.scalar(
            select(EmployeeCompensation)
            .where(EmployeeCompensation.employee_id == employee.id)
            .order_by(
                EmployeeCompensation.is_current.desc(),
                EmployeeCompensation.effective_from.desc(),
            )
            .limit(1)
        )
        if comp is not None:
            compensation_payload = {
                "base_salary": reveal_field(comp.base_salary_enc, None, key),
                "allowances": reveal_json_dict(comp.allowances_enc, key),
                "currency": comp.currency,
                "salary_basis": comp.salary_basis,
                "effective_from": comp.effective_from.isoformat(),
                "bank_account": reveal_field(comp.bank_account_enc, comp.bank_account_masked, key),
                "bank_name": comp.bank_name,
                "bhxh_book_status": comp.bhxh_book_status,
            }

    await append_audit(
        session,
        actor_user_id=user.id,
        action="discord_fast_myinfo",
        object_type="employee",
        object_id=str(employee.id),
        metadata={"channel": "discord_slash", "included_salary": compensation_payload is not None},
        ip_or_channel="discord_slash",
    )
    await session.commit()

    return {
        "discord_user_id": str(payload.discord_user_id),
        "employee_code": employee.employee_code,
        "full_name": full_name,
        "dob": employee.dob.isoformat() if employee.dob else None,
        "gender": employee.gender,
        "company": company_name,
        "department": department_name,
        "position": employee.position,
        "employment_tier": employee.employment_tier,
        "status": employee.status,
        "hire_date": employee.hire_date.isoformat() if employee.hire_date else None,
        "work_email": employee.work_email,
        "personal_email": personal_email,
        "phone": phone,
        "national_id": national_id,
        "address": address,
        "permanent_address": permanent_address,
        "temporary_address": temporary_address,
        "emergency_contact_name": emergency_contact_name,
        "emergency_contact_relation": employee.emergency_contact_relation,
        "emergency_contact_phone": emergency_contact_phone,
        "codes": [
            {"type": item.code_type, "value": item.code_value, "status": item.status}
            for item in codes
        ],
        "compensation": compensation_payload,
        "leave_balance": (
            {
                "year": current_year,
                "entitled_days": leave.entitled_days,
                "used_days": leave.used_days,
                "remaining_days": leave.remaining_days,
            }
            if leave is not None
            else None
        ),
        "vehicle_count": vehicle_count,
    }


@router.post("/vehicles")
async def discord_fast_vehicles(
    payload: DiscordVehicleQuery,
    x_internal_token: str | None = Header(default=None),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    _require_internal(x_internal_token)
    user = await _resolve_active_discord_user(session, payload.discord_user_id)
    decision = await authorize(session, user, "hr.profile.read", channel="discord_slash")
    if not decision.allowed or decision.effective_scope is None:
        await session.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Bạn không có quyền tra cứu thông tin xe.")

    scope = decision.effective_scope
    stmt = (
        select(EmployeeVehicle, Employee)
        .outerjoin(Employee, Employee.id == EmployeeVehicle.employee_id)
        .where(EmployeeVehicle.is_active.is_(True))
    )
    if scope == "self":
        if user.employee_id is None:
            await session.commit()
            return {"scope": scope, "items": []}
        stmt = stmt.where(EmployeeVehicle.employee_id == user.employee_id)
    elif scope == "department":
        allowed_depts = select(UserScopeDepartment.department_id).where(
            UserScopeDepartment.user_id == user.id
        )
        stmt = stmt.where(Employee.department_id.in_(allowed_depts))

    rows = list((await session.execute(stmt)).all())
    key = get_settings().field_encryption_key.get_secret_value()
    raw_query = (payload.query or "").strip()
    needle_text = normalize_search_text(raw_query) if raw_query else ""
    needle_plate = normalize_plate(raw_query) if raw_query else ""

    items: list[dict[str, Any]] = []
    for vehicle, employee in rows:
        plate = (
            reveal_field(vehicle.license_plate_enc, vehicle.license_plate_masked, key)
            or vehicle.license_plate_masked
        )
        owner = (
            reveal_field(employee.full_name_enc, employee.full_name, key)
            if employee is not None
            else reveal_field(vehicle.owner_name_enc, vehicle.owner_name_masked, key)
        )
        if scope != "self" and raw_query:
            matches = (
                (needle_plate and needle_plate in normalize_plate(plate))
                or (needle_text and needle_text in normalize_search_text(plate))
                or (owner is not None and needle_text in normalize_search_text(owner))
                or (
                    employee is not None
                    and needle_text in normalize_search_text(employee.employee_code)
                )
                or (
                    vehicle.brand_model is not None
                    and needle_text in normalize_search_text(vehicle.brand_model)
                )
            )
            if not matches:
                continue
        items.append(
            {
                "employee_code": employee.employee_code if employee is not None else None,
                "owner_name": owner,
                "license_plate": plate,
                "license_plate_masked": vehicle.license_plate_masked,
                "color": vehicle.color,
                "brand_model": vehicle.brand_model,
                "vehicle_type": vehicle.vehicle_type,
                "monthly_parking_enrolled": vehicle.monthly_parking_enrolled,
            }
        )

    await append_audit(
        session,
        actor_user_id=user.id,
        action="discord_fast_vehicles",
        object_type="employee_vehicle_collection",
        metadata={"scope": scope, "count": len(items)},
        ip_or_channel="discord_slash",
    )
    await session.commit()
    return {"scope": scope, "items": items[:25]}
