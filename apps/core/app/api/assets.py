from __future__ import annotations

import uuid
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.api.dependencies import get_current_user, require_permission
from apps.core.app.config import get_settings
from apps.core.app.db import get_db
from apps.core.app.models.hr import (
    AssetHandover,
    Company,
    Employee,
    EmployeeAsset,
    EmployeeDocument,
    User,
    UserScopeDepartment,
)
from apps.core.app.security.pii import reveal_field
from apps.core.app.services.audit import append_audit

router = APIRouter(prefix="/assets", tags=["assets"])


class AssetCreate(BaseModel):
    asset_code: str = Field(min_length=2, max_length=60)
    company_id: uuid.UUID | None = None
    name: str = Field(min_length=2, max_length=200)
    category: str = Field(default="laptop", min_length=2, max_length=60)
    serial_number: str | None = Field(default=None, max_length=120)
    purchase_date: date | None = None
    notes: str | None = None


class AssetHandoverPayload(BaseModel):
    employee_id: uuid.UUID
    handover_date: date = Field(default_factory=date.today)
    condition_notes: str | None = None
    document_id: uuid.UUID | None = None


class AssetReturnPayload(BaseModel):
    return_date: date = Field(default_factory=date.today)
    next_status: Literal["in_stock", "maintenance", "retired"] = "in_stock"
    condition_notes: str | None = None
    document_id: uuid.UUID | None = None


class AssetResponse(BaseModel):
    id: uuid.UUID
    asset_code: str
    company_id: uuid.UUID | None
    name: str
    category: str
    serial_number: str | None
    status: str
    assigned_employee_id: uuid.UUID | None
    assigned_employee_code: str | None = None
    assigned_employee_name: str | None = None
    assigned_at: date | None
    purchase_date: date | None
    notes: str | None


class AssetHandoverResponse(BaseModel):
    id: uuid.UUID
    asset_id: uuid.UUID
    employee_id: uuid.UUID
    employee_code: str | None = None
    employee_name: str | None = None
    action: str
    handover_date: date
    condition_notes: str | None
    document_id: uuid.UUID | None


def _serialize_asset(asset: EmployeeAsset, employee: Employee | None, key: str) -> AssetResponse:
    emp_name = (
        reveal_field(employee.full_name_enc, employee.full_name, key)
        if employee is not None
        else None
    )
    return AssetResponse(
        id=asset.id,
        asset_code=asset.asset_code,
        company_id=asset.company_id,
        name=asset.name,
        category=asset.category,
        serial_number=asset.serial_number,
        status=asset.status,
        assigned_employee_id=asset.assigned_employee_id,
        assigned_employee_code=employee.employee_code if employee is not None else None,
        assigned_employee_name=emp_name,
        assigned_at=asset.assigned_at,
        purchase_date=asset.purchase_date,
        notes=asset.notes,
    )


@router.get("", response_model=list[AssetResponse])
async def list_assets(
    asset_status: str | None = Query(default=None, alias="status"),
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[AssetResponse]:
    scope = await require_permission(session, user, "hr.profile.read")
    query = select(EmployeeAsset, Employee).outerjoin(
        Employee, Employee.id == EmployeeAsset.assigned_employee_id
    )
    if asset_status:
        query = query.where(EmployeeAsset.status == asset_status)
    if scope == "self":
        if user.employee_id is None:
            return []
        query = query.where(EmployeeAsset.assigned_employee_id == user.employee_id)
    elif scope == "department":
        allowed = select(UserScopeDepartment.department_id).where(
            UserScopeDepartment.user_id == user.id
        )
        query = query.where(Employee.department_id.in_(allowed))
    rows = list((await session.execute(query.order_by(EmployeeAsset.asset_code))).all())
    key = get_settings().field_encryption_key.get_secret_value()
    await session.commit()
    return [_serialize_asset(asset, emp, key) for asset, emp in rows]


@router.post("", response_model=AssetResponse, status_code=status.HTTP_201_CREATED)
async def create_asset(
    payload: AssetCreate,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> AssetResponse:
    await require_permission(session, user, "hr.employee.write")
    if payload.company_id is not None and await session.get(Company, payload.company_id) is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Công ty không tồn tại")
    asset = EmployeeAsset(
        asset_code=payload.asset_code.strip().upper(),
        company_id=payload.company_id,
        name=payload.name.strip(),
        category=payload.category.strip().casefold(),
        serial_number=payload.serial_number.strip() if payload.serial_number else None,
        status="in_stock",
        purchase_date=payload.purchase_date,
        notes=payload.notes,
    )
    session.add(asset)
    try:
        await session.flush()
        await append_audit(
            session,
            actor_user_id=user.id,
            action="asset_created",
            object_type="employee_asset",
            object_id=str(asset.id),
            metadata={"asset_code": asset.asset_code, "category": asset.category},
            ip_or_channel="dashboard",
        )
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Mã tài sản đã tồn tại") from exc
    key = get_settings().field_encryption_key.get_secret_value()
    return _serialize_asset(asset, None, key)


@router.post("/{asset_id}/handover", response_model=AssetResponse)
async def handover_asset(
    asset_id: uuid.UUID,
    payload: AssetHandoverPayload,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> AssetResponse:
    await require_permission(session, user, "hr.employee.write")
    asset = await session.get(EmployeeAsset, asset_id)
    if asset is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy tài sản")
    if asset.status != "in_stock":
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Chỉ có thể cấp phát tài sản đang ở trạng thái trong kho (in_stock).",
        )
    employee = await session.get(Employee, payload.employee_id)
    if employee is None or employee.status == "terminated":
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Nhân viên không tồn tại hoặc đã nghỉ việc"
        )
    if payload.document_id is not None:
        if await session.get(EmployeeDocument, payload.document_id) is None:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "Biên bản đính kèm không tồn tại"
            )
    asset.status = "assigned"
    asset.assigned_employee_id = employee.id
    asset.assigned_at = payload.handover_date
    session.add(
        AssetHandover(
            asset_id=asset.id,
            employee_id=employee.id,
            action="assign",
            handover_date=payload.handover_date,
            condition_notes=payload.condition_notes,
            document_id=payload.document_id,
            recorded_by=user.id,
        )
    )
    await append_audit(
        session,
        actor_user_id=user.id,
        action="asset_assigned",
        object_type="employee_asset",
        object_id=str(asset.id),
        metadata={"employee_id": str(employee.id), "date": payload.handover_date.isoformat()},
        ip_or_channel="dashboard",
    )
    await session.commit()
    key = get_settings().field_encryption_key.get_secret_value()
    return _serialize_asset(asset, employee, key)


@router.post("/{asset_id}/return", response_model=AssetResponse)
async def return_asset(
    asset_id: uuid.UUID,
    payload: AssetReturnPayload,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> AssetResponse:
    await require_permission(session, user, "hr.employee.write")
    asset = await session.get(EmployeeAsset, asset_id)
    if asset is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy tài sản")
    if asset.status != "assigned" or asset.assigned_employee_id is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Tài sản hiện chưa được cấp phát cho nhân viên nào."
        )
    previous_employee_id = asset.assigned_employee_id
    asset.status = payload.next_status
    asset.assigned_employee_id = None
    asset.assigned_at = None
    session.add(
        AssetHandover(
            asset_id=asset.id,
            employee_id=previous_employee_id,
            action="return",
            handover_date=payload.return_date,
            condition_notes=payload.condition_notes,
            document_id=payload.document_id,
            recorded_by=user.id,
        )
    )
    await append_audit(
        session,
        actor_user_id=user.id,
        action="asset_returned",
        object_type="employee_asset",
        object_id=str(asset.id),
        metadata={
            "previous_employee_id": str(previous_employee_id),
            "next_status": payload.next_status,
        },
        ip_or_channel="dashboard",
    )
    await session.commit()
    key = get_settings().field_encryption_key.get_secret_value()
    return _serialize_asset(asset, None, key)


@router.get("/{asset_id}/handovers", response_model=list[AssetHandoverResponse])
async def list_asset_handovers(
    asset_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[AssetHandoverResponse]:
    await require_permission(session, user, "hr.profile.read")
    rows = list(
        (
            await session.execute(
                select(AssetHandover, Employee)
                .join(Employee, Employee.id == AssetHandover.employee_id)
                .where(AssetHandover.asset_id == asset_id)
                .order_by(AssetHandover.handover_date.desc(), AssetHandover.created_at.desc())
            )
        ).all()
    )
    key = get_settings().field_encryption_key.get_secret_value()
    await session.commit()
    return [
        AssetHandoverResponse(
            id=row.id,
            asset_id=row.asset_id,
            employee_id=row.employee_id,
            employee_code=emp.employee_code,
            employee_name=reveal_field(emp.full_name_enc, emp.full_name, key),
            action=row.action,
            handover_date=row.handover_date,
            condition_notes=row.condition_notes,
            document_id=row.document_id,
        )
        for row, emp in rows
    ]
