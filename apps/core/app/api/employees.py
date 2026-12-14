import uuid
from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.api.dependencies import get_current_user, require_permission
from apps.core.app.config import get_settings
from apps.core.app.db import get_db
from apps.core.app.models.hr import (
    Department,
    Employee,
    EmployeeHistory,
    User,
    UserScopeDepartment,
)
from apps.core.app.schemas.employees import (
    EmployeeCreate,
    EmployeeHistoryResponse,
    EmployeeListResponse,
    EmployeeResponse,
    EmployeeUpdate,
)
from apps.core.app.security.crypto import EncryptionError, decrypt_field, encrypt_field
from apps.core.app.services.audit import append_audit

router = APIRouter(prefix="/employees", tags=["employees"])


@router.get("", response_model=EmployeeListResponse)
async def list_employees(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    q: str | None = Query(default=None, max_length=160),
    department_id: uuid.UUID | None = None,
    employee_status: str | None = Query(default=None, alias="status"),
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> EmployeeListResponse:
    scope = await require_permission(session, user, "hr.profile.read")
    if employee_status and employee_status not in {"active", "on_leave", "terminated"}:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Trạng thái nhân viên không hợp lệ")
    query = select(Employee)
    count_query = select(func.count(Employee.id))
    if scope == "self":
        if user.employee_id is None:
            return EmployeeListResponse(items=[], total=0, page=page, page_size=page_size)
        query = query.where(Employee.id == user.employee_id)
        count_query = count_query.where(Employee.id == user.employee_id)
    elif scope == "department":
        allowed_departments = select(UserScopeDepartment.department_id).where(
            UserScopeDepartment.user_id == user.id
        )
        query = query.where(Employee.department_id.in_(allowed_departments))
        count_query = count_query.where(Employee.department_id.in_(allowed_departments))
    if department_id is not None:
        query = query.where(Employee.department_id == department_id)
        count_query = count_query.where(Employee.department_id == department_id)
    if employee_status:
        query = query.where(Employee.status == employee_status)
        count_query = count_query.where(Employee.status == employee_status)
    if q:
        pattern = f"%{q.strip()}%"
        condition = or_(
            Employee.full_name.ilike(pattern),
            Employee.employee_code.ilike(pattern),
            Employee.work_email.ilike(pattern),
        )
        query = query.where(condition)
        count_query = count_query.where(condition)
    total = int(await session.scalar(count_query) or 0)
    employees = list(
        (
            await session.scalars(
                query.order_by(Employee.full_name, Employee.employee_code)
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        ).all()
    )
    await append_audit(
        session,
        actor_user_id=user.id,
        action="employee_list_read",
        object_type="employee_collection",
        metadata={"count": len(employees), "scope": scope, "page": page},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return EmployeeListResponse(
        items=[_serialize_employee(employee) for employee in employees],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/{employee_id}", response_model=EmployeeResponse)
async def get_employee(
    employee_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> EmployeeResponse:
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
    await append_audit(
        session,
        actor_user_id=user.id,
        action="employee_profile_read",
        object_type="employee",
        object_id=str(employee.id),
        ip_or_channel="dashboard",
    )
    await session.commit()
    return _serialize_employee(employee)


@router.get("/{employee_id}/history", response_model=list[EmployeeHistoryResponse])
async def get_employee_history(
    employee_id: uuid.UUID,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[EmployeeHistoryResponse]:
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
            await session.execute(
                select(EmployeeHistory, User.dashboard_username)
                .outerjoin(User, User.id == EmployeeHistory.changed_by)
                .where(EmployeeHistory.employee_id == employee.id)
                .order_by(EmployeeHistory.changed_at.desc(), EmployeeHistory.id.desc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        ).all()
    )
    await append_audit(
        session,
        actor_user_id=user.id,
        action="employee_history_read",
        object_type="employee",
        object_id=str(employee.id),
        metadata={"count": len(rows), "page": page},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return [
        EmployeeHistoryResponse(
            field_name=entry.field_name,
            old_value=entry.old_value,
            new_value=entry.new_value,
            changed_by=entry.changed_by,
            changed_by_username=username,
            changed_at=entry.changed_at,
        )
        for entry, username in rows
    ]


@router.post("", response_model=EmployeeResponse, status_code=status.HTTP_201_CREATED)
async def create_employee(
    payload: EmployeeCreate,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> EmployeeResponse:
    await require_permission(session, user, "hr.employee.write")
    await _validate_references(
        session, department_id=payload.department_id, manager_id=payload.manager_id
    )
    employee_code = payload.employee_code.strip()
    full_name = payload.full_name.strip()
    if not employee_code or not full_name:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Mã và tên nhân viên không được để trống")
    encrypted_national_id = _encrypt_national_id(payload.national_id)
    employee = Employee(
        employee_code=employee_code,
        full_name=full_name,
        dob=payload.dob,
        gender=payload.gender,
        work_email=_normalize_email(payload.work_email),
        personal_email=_normalize_email(payload.personal_email),
        phone=payload.phone,
        department_id=payload.department_id,
        position=payload.position,
        manager_id=payload.manager_id,
        hire_date=payload.hire_date,
        termination_date=payload.termination_date,
        status=payload.status,
        national_id_enc=encrypted_national_id,
        address=payload.address,
        notes=payload.notes,
    )
    session.add(employee)
    try:
        await session.flush()
        initial_fields = {
            "employee_code": employee.employee_code,
            "full_name": employee.full_name,
            "dob": employee.dob,
            "gender": employee.gender,
            "work_email": employee.work_email,
            "personal_email": employee.personal_email,
            "phone": employee.phone,
            "department_id": employee.department_id,
            "position": employee.position,
            "manager_id": employee.manager_id,
            "hire_date": employee.hire_date,
            "termination_date": employee.termination_date,
            "status": employee.status,
            "national_id": employee.national_id_enc,
            "address": employee.address,
            "notes": employee.notes,
        }
        for field_name, value in initial_fields.items():
            session.add(
                EmployeeHistory(
                    employee_id=employee.id,
                    field_name=field_name,
                    old_value=None,
                    new_value=(
                        "[REDACTED]"
                        if field_name == "national_id" and value
                        else _history_value(value)
                    ),
                    changed_by=user.id,
                )
            )
        await append_audit(
            session,
            actor_user_id=user.id,
            action="employee_created",
            object_type="employee",
            object_id=str(employee.id),
            metadata={"employee_code": employee.employee_code},
            ip_or_channel="dashboard",
        )
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Mã nhân viên hoặc email đã tồn tại") from exc
    return _serialize_employee(employee)


@router.patch("/{employee_id}", response_model=EmployeeResponse)
async def update_employee(
    employee_id: uuid.UUID,
    payload: EmployeeUpdate,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> EmployeeResponse:
    await require_permission(session, user, "hr.employee.write")
    employee = await session.get(Employee, employee_id)
    if employee is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy hồ sơ nhân viên")
    updates = payload.model_dump(exclude_unset=True)
    merged_status = updates.get("status", employee.status)
    merged_termination_date = updates.get("termination_date", employee.termination_date)
    _validate_termination(merged_status, merged_termination_date)
    manager_id = updates.get("manager_id", employee.manager_id)
    department_id = updates.get("department_id", employee.department_id)
    await _validate_references(
        session, department_id=department_id, manager_id=manager_id, employee_id=employee.id
    )

    old_status = employee.status
    for field, value in updates.items():
        model_field = "national_id_enc" if field == "national_id" else field
        old_value = getattr(employee, model_field)
        new_value = _encrypt_national_id(value) if field == "national_id" else value
        if field in {"work_email", "personal_email"}:
            new_value = _normalize_email(new_value)
        setattr(employee, model_field, new_value)
        if old_value != new_value:
            history_old = "[REDACTED]" if field == "national_id" else _history_value(old_value)
            history_new = "[REDACTED]" if field == "national_id" else _history_value(new_value)
            session.add(
                EmployeeHistory(
                    employee_id=employee.id,
                    field_name=field,
                    old_value=history_old,
                    new_value=history_new,
                    changed_by=user.id,
                )
            )
    try:
        await session.flush()
        await append_audit(
            session,
            actor_user_id=user.id,
            action="employee_updated",
            object_type="employee",
            object_id=str(employee.id),
            metadata={"changed_fields": sorted(updates)},
            ip_or_channel="dashboard",
        )
        if old_status != employee.status and employee.status == "terminated":
            linked_user = await session.scalar(
                select(User).where(User.employee_id == employee.id)
            )
            if linked_user is not None:
                linked_user.is_active = False
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Email đã được gán cho nhân viên khác") from exc
    return _serialize_employee(employee)


def _serialize_employee(employee: Employee) -> EmployeeResponse:
    national_id = None
    if employee.national_id_enc:
        key = get_settings().field_encryption_key.get_secret_value()
        try:
            national_id = decrypt_field(employee.national_id_enc, key)
        except EncryptionError as exc:
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "Không thể giải mã dữ liệu hồ sơ; kiểm tra FIELD_ENCRYPTION_KEY",
            ) from exc
    return EmployeeResponse(
        id=employee.id,
        employee_code=employee.employee_code,
        full_name=employee.full_name,
        dob=employee.dob,
        gender=employee.gender,
        work_email=employee.work_email,
        personal_email=employee.personal_email,
        phone=employee.phone,
        department_id=employee.department_id,
        position=employee.position,
        manager_id=employee.manager_id,
        hire_date=employee.hire_date,
        termination_date=employee.termination_date,
        status=employee.status,
        national_id=national_id,
        address=employee.address,
        notes=employee.notes,
    )


def _encrypt_national_id(value: str | None) -> str | None:
    if value is None:
        return None
    key = get_settings().field_encryption_key.get_secret_value()
    try:
        return encrypt_field(value.strip(), key)
    except EncryptionError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Mã hóa hồ sơ chưa sẵn sàng; kiểm tra FIELD_ENCRYPTION_KEY",
        ) from exc


async def _validate_references(
    session: AsyncSession,
    *,
    department_id: uuid.UUID | None,
    manager_id: uuid.UUID | None,
    employee_id: uuid.UUID | None = None,
) -> None:
    if department_id is not None and await session.get(Department, department_id) is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Phòng ban không tồn tại")
    if manager_id is None:
        return
    seen = {employee_id} if employee_id else set()
    current_id: uuid.UUID | None = manager_id
    while current_id is not None:
        if current_id in seen:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Quản lý không được tạo vòng lặp")
        seen.add(current_id)
        manager = await session.get(Employee, current_id)
        if manager is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Quản lý không tồn tại")
        current_id = manager.manager_id


def _normalize_email(value: str | None) -> str | None:
    return value.strip().casefold() if value else None


def _history_value(value: object) -> str | None:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if value is None:
        return None
    return str(value)


def _validate_termination(status_value: str, termination_date: date | None) -> None:
    if status_value == "terminated" and termination_date is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Nhân viên đã nghỉ việc cần có ngày nghỉ",
        )
    if status_value != "terminated" and termination_date is not None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Chỉ nhân viên đã nghỉ việc mới có ngày nghỉ",
        )
