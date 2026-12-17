from __future__ import annotations

import io
import uuid
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.api.dependencies import get_current_user, require_permission
from apps.core.app.config import get_settings
from apps.core.app.db import get_db
from apps.core.app.models.hr import (
    Company,
    Employee,
    EmployeeCode,
    EmployeeDocument,
    EmployeeVehicle,
    PublicHoliday,
    User,
    UserScopeDepartment,
)
from apps.core.app.security.crypto import EncryptionError
from apps.core.app.security.pii import (
    normalize_plate,
    normalize_search_text,
    protect_full_name,
    protect_vehicle_plate,
    reveal_field,
)
from apps.core.app.services.audit import append_audit
from apps.core.app.services.parking_export import ParkingExportRow, build_monthly_parking_xlsx

router = APIRouter(tags=["hr-records"])


class CompanyCreate(BaseModel):
    code: str = Field(min_length=2, max_length=40)
    name: str = Field(min_length=2, max_length=200)
    tax_code: str | None = Field(default=None, max_length=40)
    legal_rep_name: str | None = Field(default=None, max_length=200)
    address: str | None = None
    logo_path: str | None = None


class CompanyResponse(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    tax_code: str | None
    legal_rep_name: str | None
    address: str | None
    logo_path: str | None
    is_active: bool


class EmployeeCodeCreate(BaseModel):
    code_type: Literal["BOD", "TTS", "PART_TIME", "FULL_TIME", "OTHER"]
    code_value: str = Field(min_length=2, max_length=40)
    issued_date: date | None = None
    effective_date: date | None = None
    status: Literal["active", "historical", "revoked"] = "active"
    notes: str | None = None


class EmployeeCodeResponse(BaseModel):
    id: uuid.UUID
    employee_id: uuid.UUID
    code_type: str
    code_value: str
    issued_date: date | None
    effective_date: date | None
    status: str
    notes: str | None


class EmployeeDocumentCreate(BaseModel):
    doc_type: str = Field(min_length=2, max_length=40)
    title: str = Field(min_length=1, max_length=240)
    storage_url: str = Field(min_length=1, max_length=2048)
    sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    notes: str | None = None


class EmployeeDocumentResponse(BaseModel):
    id: uuid.UUID
    employee_id: uuid.UUID
    doc_type: str
    title: str
    storage_url: str
    sha256: str | None
    notes: str | None


class EmployeeVehicleCreate(BaseModel):
    employee_id: uuid.UUID | None = None
    owner_name: str | None = Field(default=None, max_length=240)
    license_plate: str = Field(min_length=4, max_length=40)
    color: str | None = Field(default=None, max_length=60)
    brand_model: str | None = Field(default=None, max_length=120)
    vehicle_type: Literal["motorbike", "car", "bicycle", "other"] = "motorbike"
    monthly_parking_enrolled: bool = True
    is_active: bool = True
    notes: str | None = None


class EmployeeVehicleUpdate(BaseModel):
    employee_id: uuid.UUID | None = None
    owner_name: str | None = Field(default=None, max_length=240)
    license_plate: str | None = Field(default=None, min_length=4, max_length=40)
    color: str | None = Field(default=None, max_length=60)
    brand_model: str | None = Field(default=None, max_length=120)
    vehicle_type: Literal["motorbike", "car", "bicycle", "other"] | None = None
    monthly_parking_enrolled: bool | None = None
    is_active: bool | None = None
    notes: str | None = None


class EmployeeVehicleResponse(BaseModel):
    id: uuid.UUID
    employee_id: uuid.UUID | None
    employee_code: str | None = None
    employee_name: str | None = None
    owner_name_masked: str | None = None
    license_plate: str
    license_plate_masked: str
    color: str | None
    brand_model: str | None
    vehicle_type: str
    monthly_parking_enrolled: bool
    is_active: bool
    notes: str | None


class PublicHolidayCreate(BaseModel):
    holiday_date: date
    name: str = Field(min_length=2, max_length=200)
    is_working_day_override: bool = False
    notes: str | None = None


class PublicHolidayResponse(BaseModel):
    id: uuid.UUID
    holiday_date: date
    name: str
    year: int
    is_working_day_override: bool
    notes: str | None


def _require_key() -> str:
    key = get_settings().field_encryption_key.get_secret_value()
    if not key:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Mã hóa hồ sơ chưa sẵn sàng; kiểm tra FIELD_ENCRYPTION_KEY",
        )
    return key


def _serialize_vehicle(
    vehicle: EmployeeVehicle,
    employee: Employee | None,
    key: str,
) -> EmployeeVehicleResponse:
    try:
        plate = (
            reveal_field(vehicle.license_plate_enc, vehicle.license_plate_masked, key)
            or vehicle.license_plate_masked
        )
        employee_name = (
            reveal_field(employee.full_name_enc, employee.full_name, key)
            if employee is not None
            else reveal_field(vehicle.owner_name_enc, vehicle.owner_name_masked, key)
        )
        owner_masked = employee.full_name if employee is not None else vehicle.owner_name_masked
    except EncryptionError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Không thể giải mã dữ liệu xe; kiểm tra FIELD_ENCRYPTION_KEY",
        ) from exc
    return EmployeeVehicleResponse(
        id=vehicle.id,
        employee_id=vehicle.employee_id,
        employee_code=employee.employee_code if employee is not None else None,
        employee_name=employee_name,
        owner_name_masked=owner_masked,
        license_plate=plate,
        license_plate_masked=vehicle.license_plate_masked,
        color=vehicle.color,
        brand_model=vehicle.brand_model,
        vehicle_type=vehicle.vehicle_type,
        monthly_parking_enrolled=vehicle.monthly_parking_enrolled,
        is_active=vehicle.is_active,
        notes=vehicle.notes,
    )


@router.get("/companies", response_model=list[CompanyResponse])
async def list_companies(
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[CompanyResponse]:
    await require_permission(session, user, "hr.profile.read")
    rows = list((await session.scalars(select(Company).order_by(Company.name))).all())
    await session.commit()
    return [
        CompanyResponse(
            id=row.id,
            code=row.code,
            name=row.name,
            tax_code=row.tax_code,
            legal_rep_name=row.legal_rep_name,
            address=row.address,
            logo_path=row.logo_path,
            is_active=row.is_active,
        )
        for row in rows
    ]


@router.post("/companies", response_model=CompanyResponse, status_code=status.HTTP_201_CREATED)
async def create_company(
    payload: CompanyCreate,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> CompanyResponse:
    await require_permission(session, user, "hr.employee.write")
    company = Company(
        code=payload.code.strip().upper(),
        name=payload.name.strip(),
        tax_code=payload.tax_code.strip() if payload.tax_code else None,
        legal_rep_name=payload.legal_rep_name.strip() if payload.legal_rep_name else None,
        address=payload.address,
        logo_path=payload.logo_path,
    )
    session.add(company)
    try:
        await session.flush()
        await append_audit(
            session,
            actor_user_id=user.id,
            action="company_created",
            object_type="company",
            object_id=str(company.id),
            metadata={"code": company.code},
            ip_or_channel="dashboard",
        )
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Mã hoặc tên công ty đã tồn tại") from exc
    return CompanyResponse(
        id=company.id,
        code=company.code,
        name=company.name,
        tax_code=company.tax_code,
        legal_rep_name=company.legal_rep_name,
        address=company.address,
        logo_path=company.logo_path,
        is_active=company.is_active,
    )


@router.get("/employees/{employee_id}/codes", response_model=list[EmployeeCodeResponse])
async def list_employee_codes(
    employee_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[EmployeeCodeResponse]:
    employee = await session.get(Employee, employee_id)
    if employee is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy hồ sơ nhân viên")
    await require_permission(
        session,
        user,
        "hr.profile.read",
        employee_id=employee.id,
        department_id=employee.department_id,
    )
    rows = list(
        (
            await session.scalars(
                select(EmployeeCode)
                .where(EmployeeCode.employee_id == employee.id)
                .order_by(EmployeeCode.effective_date.desc().nullslast(), EmployeeCode.created_at)
            )
        ).all()
    )
    await session.commit()
    return [
        EmployeeCodeResponse(
            id=row.id,
            employee_id=row.employee_id,
            code_type=row.code_type,
            code_value=row.code_value,
            issued_date=row.issued_date,
            effective_date=row.effective_date,
            status=row.status,
            notes=row.notes,
        )
        for row in rows
    ]


@router.post(
    "/employees/{employee_id}/codes",
    response_model=EmployeeCodeResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_employee_code(
    employee_id: uuid.UUID,
    payload: EmployeeCodeCreate,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> EmployeeCodeResponse:
    await require_permission(session, user, "hr.employee.write")
    employee = await session.get(Employee, employee_id)
    if employee is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy hồ sơ nhân viên")
    code = EmployeeCode(
        employee_id=employee.id,
        code_type=payload.code_type,
        code_value=payload.code_value.strip(),
        issued_date=payload.issued_date,
        effective_date=payload.effective_date,
        status=payload.status,
        notes=payload.notes,
    )
    session.add(code)
    try:
        await session.flush()
        await append_audit(
            session,
            actor_user_id=user.id,
            action="employee_code_created",
            object_type="employee_code",
            object_id=str(code.id),
            metadata={"employee_id": str(employee.id), "code_type": code.code_type},
            ip_or_channel="dashboard",
        )
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Mã nhân sự đã tồn tại hoặc nhân viên đã có loại mã này"
        ) from exc
    return EmployeeCodeResponse(
        id=code.id,
        employee_id=code.employee_id,
        code_type=code.code_type,
        code_value=code.code_value,
        issued_date=code.issued_date,
        effective_date=code.effective_date,
        status=code.status,
        notes=code.notes,
    )


@router.get("/employees/{employee_id}/documents", response_model=list[EmployeeDocumentResponse])
async def list_employee_documents(
    employee_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[EmployeeDocumentResponse]:
    employee = await session.get(Employee, employee_id)
    if employee is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy hồ sơ nhân viên")
    await require_permission(
        session,
        user,
        "hr.profile.read",
        employee_id=employee.id,
        department_id=employee.department_id,
    )
    rows = list(
        (
            await session.scalars(
                select(EmployeeDocument)
                .where(EmployeeDocument.employee_id == employee.id)
                .order_by(EmployeeDocument.created_at.desc())
            )
        ).all()
    )
    await session.commit()
    return [
        EmployeeDocumentResponse(
            id=row.id,
            employee_id=row.employee_id,
            doc_type=row.doc_type,
            title=row.title,
            storage_url=row.storage_url,
            sha256=row.sha256,
            notes=row.notes,
        )
        for row in rows
    ]


@router.post(
    "/employees/{employee_id}/documents",
    response_model=EmployeeDocumentResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_employee_document(
    employee_id: uuid.UUID,
    payload: EmployeeDocumentCreate,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> EmployeeDocumentResponse:
    await require_permission(session, user, "hr.employee.write")
    employee = await session.get(Employee, employee_id)
    if employee is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy hồ sơ nhân viên")
    doc = EmployeeDocument(
        employee_id=employee.id,
        doc_type=payload.doc_type.strip().upper(),
        title=payload.title.strip(),
        storage_url=payload.storage_url.strip(),
        sha256=payload.sha256,
        notes=payload.notes,
        uploaded_by=user.id,
    )
    session.add(doc)
    await session.flush()
    await append_audit(
        session,
        actor_user_id=user.id,
        action="employee_document_created",
        object_type="employee_document",
        object_id=str(doc.id),
        metadata={"employee_id": str(employee.id), "doc_type": doc.doc_type},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return EmployeeDocumentResponse(
        id=doc.id,
        employee_id=doc.employee_id,
        doc_type=doc.doc_type,
        title=doc.title,
        storage_url=doc.storage_url,
        sha256=doc.sha256,
        notes=doc.notes,
    )


@router.get("/vehicles", response_model=list[EmployeeVehicleResponse])
async def list_vehicles(
    q: str | None = Query(default=None, max_length=120),
    active_only: bool = True,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[EmployeeVehicleResponse]:
    scope = await require_permission(session, user, "hr.profile.read")
    query = select(EmployeeVehicle, Employee).outerjoin(
        Employee, Employee.id == EmployeeVehicle.employee_id
    )
    if active_only:
        query = query.where(EmployeeVehicle.is_active.is_(True))
    if scope == "self":
        if user.employee_id is None:
            return []
        query = query.where(EmployeeVehicle.employee_id == user.employee_id)
    elif scope == "department":
        allowed_departments = select(UserScopeDepartment.department_id).where(
            UserScopeDepartment.user_id == user.id
        )
        query = query.where(Employee.department_id.in_(allowed_departments))
    rows = list((await session.execute(query)).all())
    key = _require_key()
    items = [_serialize_vehicle(vehicle, employee, key) for vehicle, employee in rows]
    if q and q.strip():
        needle_text = normalize_search_text(q)
        needle_plate = normalize_plate(q)
        items = [
            item
            for item in items
            if (needle_plate and needle_plate in normalize_plate(item.license_plate))
            or needle_text in normalize_search_text(item.license_plate)
            or (
                item.employee_name is not None
                and needle_text in normalize_search_text(item.employee_name)
            )
            or (
                item.employee_code is not None
                and needle_text in normalize_search_text(item.employee_code)
            )
            or (
                item.brand_model is not None
                and needle_text in normalize_search_text(item.brand_model)
            )
        ]
    items.sort(key=lambda item: (item.employee_code or "", item.license_plate_masked))
    await append_audit(
        session,
        actor_user_id=user.id,
        action="employee_vehicles_read",
        object_type="employee_vehicle_collection",
        metadata={"count": len(items), "scope": scope},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return items


@router.post(
    "/vehicles", response_model=EmployeeVehicleResponse, status_code=status.HTTP_201_CREATED
)
async def create_vehicle(
    payload: EmployeeVehicleCreate,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> EmployeeVehicleResponse:
    await require_permission(session, user, "hr.employee.write")
    employee: Employee | None = None
    if payload.employee_id is not None:
        employee = await session.get(Employee, payload.employee_id)
        if employee is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Nhân viên không tồn tại")
    key = _require_key()
    try:
        protected = protect_vehicle_plate(payload.license_plate, key)
        protected_owner = (
            protect_full_name(payload.owner_name, key)
            if payload.owner_name and payload.owner_name.strip()
            else None
        )
    except EncryptionError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Mã hóa hồ sơ chưa sẵn sàng; kiểm tra FIELD_ENCRYPTION_KEY",
        ) from exc
    vehicle = EmployeeVehicle(
        employee_id=payload.employee_id,
        owner_name_masked=protected_owner.masked if protected_owner else None,
        owner_name_enc=protected_owner.encrypted if protected_owner else None,
        owner_name_hmac=protected_owner.hmac if protected_owner else None,
        license_plate_masked=protected.masked,
        license_plate_enc=protected.encrypted,
        license_plate_hmac=protected.hmac,
        color=payload.color.strip() if payload.color else None,
        brand_model=payload.brand_model.strip() if payload.brand_model else None,
        vehicle_type=payload.vehicle_type,
        monthly_parking_enrolled=payload.monthly_parking_enrolled,
        is_active=payload.is_active,
        notes=payload.notes,
    )
    session.add(vehicle)
    try:
        await session.flush()
        await append_audit(
            session,
            actor_user_id=user.id,
            action="employee_vehicle_created",
            object_type="employee_vehicle",
            object_id=str(vehicle.id),
            metadata={
                "employee_id": str(payload.employee_id) if payload.employee_id else None,
                "vehicle_type": vehicle.vehicle_type,
            },
            ip_or_channel="dashboard",
        )
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Biển số xe đã được đăng ký") from exc
    return _serialize_vehicle(vehicle, employee, key)


@router.patch("/vehicles/{vehicle_id}", response_model=EmployeeVehicleResponse)
async def update_vehicle(
    vehicle_id: uuid.UUID,
    payload: EmployeeVehicleUpdate,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> EmployeeVehicleResponse:
    await require_permission(session, user, "hr.employee.write")
    vehicle = await session.get(EmployeeVehicle, vehicle_id)
    if vehicle is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy thông tin xe")
    updates = payload.model_dump(exclude_unset=True)
    key = _require_key()
    if "employee_id" in updates and updates["employee_id"] is not None:
        if await session.get(Employee, updates["employee_id"]) is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Nhân viên không tồn tại")
    if "owner_name" in updates:
        raw_owner = updates.pop("owner_name")
        if raw_owner and raw_owner.strip():
            protected_owner = protect_full_name(raw_owner, key)
            vehicle.owner_name_masked = protected_owner.masked
            vehicle.owner_name_enc = protected_owner.encrypted
            vehicle.owner_name_hmac = protected_owner.hmac
        else:
            vehicle.owner_name_masked = None
            vehicle.owner_name_enc = None
            vehicle.owner_name_hmac = None
    if "license_plate" in updates and updates["license_plate"] is not None:
        protected = protect_vehicle_plate(updates.pop("license_plate"), key)
        vehicle.license_plate_masked = protected.masked
        vehicle.license_plate_enc = protected.encrypted
        vehicle.license_plate_hmac = protected.hmac
    for field, value in updates.items():
        setattr(vehicle, field, value)
    try:
        await session.flush()
        await append_audit(
            session,
            actor_user_id=user.id,
            action="employee_vehicle_updated",
            object_type="employee_vehicle",
            object_id=str(vehicle.id),
            metadata={"changed_fields": sorted(payload.model_dump(exclude_unset=True))},
            ip_or_channel="dashboard",
        )
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Biển số xe đã được đăng ký") from exc
    employee = await session.get(Employee, vehicle.employee_id) if vehicle.employee_id else None
    return _serialize_vehicle(vehicle, employee, key)


@router.delete("/vehicles/{vehicle_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_vehicle(
    vehicle_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    await require_permission(session, user, "hr.employee.write")
    vehicle = await session.get(EmployeeVehicle, vehicle_id)
    if vehicle is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy thông tin xe")
    await append_audit(
        session,
        actor_user_id=user.id,
        action="employee_vehicle_deleted",
        object_type="employee_vehicle",
        object_id=str(vehicle.id),
        metadata={
            "employee_id": str(vehicle.employee_id) if vehicle.employee_id else None,
            "vehicle_type": vehicle.vehicle_type,
            "license_plate_masked": vehicle.license_plate_masked,
        },
        ip_or_channel="dashboard",
    )
    await session.delete(vehicle)
    await session.commit()


@router.get("/vehicles/export-monthly")
async def export_monthly_parking(
    month: str = Query(
        default_factory=lambda: date.today().strftime("%Y-%m"),
        pattern=r"^\d{4}-(0[1-9]|1[0-2])$",
    ),
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> StreamingResponse:
    await require_permission(session, user, "hr.employee.write")
    rows = list(
        (
            await session.execute(
                select(EmployeeVehicle, Employee)
                .outerjoin(Employee, Employee.id == EmployeeVehicle.employee_id)
                .where(
                    EmployeeVehicle.is_active.is_(True),
                    EmployeeVehicle.monthly_parking_enrolled.is_(True),
                )
            )
        ).all()
    )
    key = _require_key()
    export_rows: list[ParkingExportRow] = []
    for vehicle, employee in rows:
        item = _serialize_vehicle(vehicle, employee, key)
        export_rows.append(
            ParkingExportRow(
                owner_name=item.employee_name or item.employee_code or "Chưa gán",
                license_plate=item.license_plate,
                color=item.color or "",
                brand_model=item.brand_model or "",
                vehicle_type=item.vehicle_type,
                notes=item.notes or "",
            )
        )
    export_rows.sort(key=lambda r: (0 if r.vehicle_type == "car" else 1, r.owner_name))
    year_part, month_part = month.split("-")
    month_label = f"{month_part}/{year_part}"
    content, summary = build_monthly_parking_xlsx(export_rows, month_label=month_label)
    await append_audit(
        session,
        actor_user_id=user.id,
        action="monthly_parking_exported",
        object_type="employee_vehicle_collection",
        metadata={"month": month, **summary},
        ip_or_channel="dashboard",
    )
    await session.commit()
    filename = f"Phieu_dang_ky_gui_xe_{month}.xlsx"
    return StreamingResponse(
        io.BytesIO(content),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/public-holidays", response_model=list[PublicHolidayResponse])
async def list_public_holidays(
    year: int | None = Query(default=None, ge=2020, le=2100),
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[PublicHolidayResponse]:
    await require_permission(session, user, "hr.leave.read")
    query = select(PublicHoliday).order_by(PublicHoliday.holiday_date)
    if year is not None:
        query = query.where(PublicHoliday.year == year)
    rows = list((await session.scalars(query)).all())
    await session.commit()
    return [
        PublicHolidayResponse(
            id=row.id,
            holiday_date=row.holiday_date,
            name=row.name,
            year=row.year,
            is_working_day_override=row.is_working_day_override,
            notes=row.notes,
        )
        for row in rows
    ]


@router.post(
    "/public-holidays", response_model=PublicHolidayResponse, status_code=status.HTTP_201_CREATED
)
async def create_public_holiday(
    payload: PublicHolidayCreate,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> PublicHolidayResponse:
    await require_permission(session, user, "hr.employee.write")
    holiday = PublicHoliday(
        holiday_date=payload.holiday_date,
        name=payload.name.strip(),
        year=payload.holiday_date.year,
        is_working_day_override=payload.is_working_day_override,
        notes=payload.notes,
    )
    session.add(holiday)
    try:
        await session.flush()
        await append_audit(
            session,
            actor_user_id=user.id,
            action="public_holiday_created",
            object_type="public_holiday",
            object_id=str(holiday.id),
            metadata={"holiday_date": holiday.holiday_date.isoformat()},
            ip_or_channel="dashboard",
        )
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Ngày lễ này đã được cấu hình") from exc
    return PublicHolidayResponse(
        id=holiday.id,
        holiday_date=holiday.holiday_date,
        name=holiday.name,
        year=holiday.year,
        is_working_day_override=holiday.is_working_day_override,
        notes=holiday.notes,
    )
