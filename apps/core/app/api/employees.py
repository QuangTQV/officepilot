import hashlib
import hmac
import json
import secrets
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.api.dependencies import get_current_user, require_permission
from apps.core.app.config import get_settings
from apps.core.app.db import get_db
from apps.core.app.models.hr import (
    Company,
    Department,
    Employee,
    EmployeeCompensation,
    EmployeeContract,
    EmployeeHistory,
    LeaveBalance,
    LeaveRequest,
    Role,
    TelegramLinkCode,
    User,
    UserScopeDepartment,
)
from apps.core.app.schemas.employee_details import (
    EmployeeCompensationResponse,
    EmployeeContractResponse,
    EmployeeLeaveBalanceResponse,
    EmployeeLeaveRequestResponse,
    EmployeeTelegramStatusResponse,
)
from apps.core.app.schemas.employees import (
    EmployeeCreate,
    EmployeeHistoryResponse,
    EmployeeListResponse,
    EmployeeResponse,
    EmployeeUpdate,
)
from apps.core.app.schemas.rbac import UserDiscordUpdate
from apps.core.app.schemas.telegram import TelegramLinkCodeResponse
from apps.core.app.security.crypto import EncryptionError, decrypt_field, encrypt_field
from apps.core.app.security.pii import (
    normalize_search_text,
    protect_email,
    protect_full_name,
    protect_phone,
    reveal_field,
)
from apps.core.app.services.audit import append_audit
from apps.core.app.services.discord_identity import claim_discord_user_id

REDACTED_HISTORY_FIELDS = {
    "national_id",
    "address",
    "permanent_address",
    "temporary_address",
    "emergency_contact_name",
    "emergency_contact_phone",
}

router = APIRouter(prefix="/employees", tags=["employees"])
TELEGRAM_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _identity_code_hash(code: str) -> str:
    key = get_settings().app_secret_key.get_secret_value()
    if len(key.encode("utf-8")) < 32:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "APP_SECRET_KEY cần tối thiểu 32 byte để tạo mã liên kết",
        )
    return hmac.new(key.encode(), code.encode(), hashlib.sha256).hexdigest()


@router.post(
    "/{employee_id}/telegram-link-code",
    response_model=TelegramLinkCodeResponse,
)
async def create_telegram_link_code(
    employee_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> TelegramLinkCodeResponse:
    return await _create_employee_link_code(employee_id, "telegram", session, user)


@router.post(
    "/{employee_id}/discord-link-code",
    response_model=TelegramLinkCodeResponse,
)
async def create_discord_link_code(
    employee_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> TelegramLinkCodeResponse:
    return await _create_employee_link_code(employee_id, "discord", session, user)


async def _ensure_employee_chat_user(session: AsyncSession, employee: Employee) -> User:
    linked_user = await session.scalar(select(User).where(User.employee_id == employee.id))
    if linked_user is not None:
        return linked_user
    emp_role = await session.scalar(select(Role).where(Role.code == "employee"))
    if emp_role is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Thiếu vai trò nhân viên mặc định"
        )
    linked_user = User(
        employee_id=employee.id,
        role_id=emp_role.id,
        dashboard_username=None,
        password_hash=None,
        is_active=(employee.status != "terminated"),
    )
    session.add(linked_user)
    await session.flush()
    return linked_user


async def _require_privileged_identity_permission(
    session: AsyncSession, actor: User, linked_user: User | None
) -> None:
    if linked_user is not None and linked_user.role_id is not None:
        linked_role = await session.get(Role, linked_user.role_id)
        if linked_role is not None and linked_role.code != "employee":
            await require_permission(session, actor, "rbac.manage")


async def _sync_employee_discord_identity(
    session: AsyncSession,
    actor: User,
    employee: Employee,
    discord_user_id: int | None,
    *,
    overwrite: bool = False,
) -> tuple[str | None, str | None]:
    linked_user = await session.scalar(select(User).where(User.employee_id == employee.id))
    previous = (
        str(linked_user.discord_user_id)
        if (linked_user is not None and linked_user.discord_user_id is not None)
        else None
    )
    target_str = str(discord_user_id) if discord_user_id is not None else None
    if previous == target_str:
        return previous, None
    await _require_privileged_identity_permission(session, actor, linked_user)
    reassigned = None
    if discord_user_id is None:
        if linked_user is not None:
            linked_user.discord_user_id = None
    else:
        reassigned = await claim_discord_user_id(
            session,
            actor,
            discord_user_id,
            target_user_id=linked_user.id if linked_user is not None else None,
            overwrite=overwrite,
            enforce_privileged_guard=True,
            require_permission_fn=require_permission,
            append_audit_fn=append_audit,
        )
        if linked_user is None:
            linked_user = await _ensure_employee_chat_user(session, employee)
        linked_user.discord_user_id = discord_user_id
    await session.flush()
    session.add(
        EmployeeHistory(
            employee_id=employee.id,
            field_name="discord_user_id",
            old_value=previous,
            new_value=target_str,
            changed_by=actor.id,
        )
    )
    audit_meta: dict[str, object] = {"before": previous, "after": target_str}
    if reassigned is not None:
        audit_meta["reassigned_from"] = reassigned.label
    await append_audit(
        session,
        actor_user_id=actor.id,
        action="employee_discord_updated",
        object_type="employee",
        object_id=str(employee.id),
        metadata=audit_meta,
        ip_or_channel="dashboard",
    )
    return target_str, (reassigned.label if reassigned is not None else None)


async def _create_employee_link_code(
    employee_id: uuid.UUID,
    platform: str,
    session: AsyncSession,
    user: User,
) -> TelegramLinkCodeResponse:
    await require_permission(session, user, "hr.employee.write")
    employee = await session.get(Employee, employee_id)
    if employee is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy hồ sơ nhân viên")
    if employee.status == "terminated":
        raise HTTPException(status.HTTP_409_CONFLICT, "Nhân viên đã nghỉ việc")
    linked_user = await session.scalar(select(User).where(User.employee_id == employee.id))
    await _require_privileged_identity_permission(session, user, linked_user)
    if linked_user is None:
        linked_user = await _ensure_employee_chat_user(session, employee)
    if not linked_user.is_active:
        raise HTTPException(status.HTTP_409_CONFLICT, "Nhân viên chưa có tài khoản hoạt động")

    now = datetime.now(UTC)
    code = "".join(secrets.choice(TELEGRAM_CODE_ALPHABET) for _ in range(8))
    code_hash = _identity_code_hash(code)
    active_codes = await session.scalars(
        select(TelegramLinkCode).where(
            TelegramLinkCode.employee_id == employee.id,
            TelegramLinkCode.platform == platform,
            TelegramLinkCode.used_at.is_(None),
            TelegramLinkCode.expires_at > now,
        )
    )
    for active_code in active_codes:
        active_code.used_at = now
    expires_at = now + timedelta(minutes=10)
    session.add(
        TelegramLinkCode(
            employee_id=employee.id,
            code_hash=code_hash,
            created_by=user.id,
            expires_at=expires_at,
            platform=platform,
        )
    )
    await append_audit(
        session,
        actor_user_id=user.id,
        action=f"{platform}_link_code_created",
        object_type="employee",
        object_id=str(employee.id),
        metadata={"platform": platform, "expires_at": expires_at.isoformat()},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return TelegramLinkCodeResponse(code=code, expires_at=expires_at)


@router.delete("/{employee_id}/telegram-link")
async def unlink_employee_telegram(
    employee_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, bool]:
    return await _unlink_employee_identity(employee_id, "telegram", session, user)


@router.delete("/{employee_id}/discord-link")
async def unlink_employee_discord(
    employee_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, bool]:
    return await _unlink_employee_identity(employee_id, "discord", session, user)


async def _unlink_employee_identity(
    employee_id: uuid.UUID,
    platform: str,
    session: AsyncSession,
    user: User,
) -> dict[str, bool]:
    await require_permission(session, user, "hr.employee.write")
    employee = await session.get(Employee, employee_id)
    if employee is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy hồ sơ nhân viên")
    linked_user = await session.scalar(select(User).where(User.employee_id == employee.id))
    await _require_privileged_identity_permission(session, user, linked_user)
    identity_field = f"{platform}_user_id"
    linked = bool(linked_user and getattr(linked_user, identity_field) is not None)
    if linked_user is not None:
        setattr(linked_user, identity_field, None)
    now = datetime.now(UTC)
    unused_codes = await session.scalars(
        select(TelegramLinkCode).where(
            TelegramLinkCode.employee_id == employee.id,
            TelegramLinkCode.platform == platform,
            TelegramLinkCode.used_at.is_(None),
        )
    )
    for code in unused_codes:
        code.used_at = now
    await append_audit(
        session,
        actor_user_id=user.id,
        action=f"{platform}_unlinked",
        object_type="employee",
        object_id=str(employee.id),
        metadata={"platform": platform, "was_linked": linked},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {"linked": False}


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
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "Trạng thái nhân viên không hợp lệ"
        )
    query = select(Employee)
    if scope == "self":
        if user.employee_id is None:
            return EmployeeListResponse(items=[], total=0, page=page, page_size=page_size)
        query = query.where(Employee.id == user.employee_id)
    elif scope == "department":
        allowed_departments = select(UserScopeDepartment.department_id).where(
            UserScopeDepartment.user_id == user.id
        )
        query = query.where(Employee.department_id.in_(allowed_departments))
    if department_id is not None:
        query = query.where(Employee.department_id == department_id)
    if employee_status:
        query = query.where(Employee.status == employee_status)
    all_rows = list((await session.scalars(query)).all())
    discord_by_emp: dict[uuid.UUID, str] = {}
    if all_rows:
        emp_ids = [row.id for row in all_rows]
        user_rows = (
            await session.execute(
                select(User.employee_id, User.discord_user_id).where(
                    User.employee_id.in_(emp_ids),
                    User.discord_user_id.is_not(None),
                )
            )
        ).all()
        for emp_id, did in user_rows:
            if emp_id is not None and did is not None:
                discord_by_emp[emp_id] = str(did)
    serialized = [
        _serialize_employee(employee, discord_user_id=discord_by_emp.get(employee.id))
        for employee in all_rows
    ]
    if q and q.strip():
        needle = normalize_search_text(q)
        serialized = [
            item
            for item in serialized
            if needle in normalize_search_text(item.full_name)
            or needle in normalize_search_text(item.employee_code)
            or (item.work_email is not None and needle in item.work_email.casefold())
            or (item.discord_user_id is not None and needle in item.discord_user_id)
        ]
    serialized.sort(key=lambda item: (normalize_search_text(item.full_name), item.employee_code))
    total = len(serialized)
    start = (page - 1) * page_size
    page_items = serialized[start : start + page_size]
    await append_audit(
        session,
        actor_user_id=user.id,
        action="employee_list_read",
        object_type="employee_collection",
        metadata={"count": len(page_items), "scope": scope, "page": page},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return EmployeeListResponse(
        items=page_items,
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
    linked_discord = await session.scalar(
        select(User.discord_user_id).where(User.employee_id == employee.id)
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
    return _serialize_employee(
        employee,
        discord_user_id=str(linked_discord) if linked_discord is not None else None,
    )


@router.put("/{employee_id}/discord", response_model=EmployeeResponse)
async def set_employee_discord(
    employee_id: uuid.UUID,
    payload: UserDiscordUpdate,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> EmployeeResponse:
    await require_permission(session, user, "hr.employee.write")
    employee = await session.get(Employee, employee_id)
    if employee is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy hồ sơ nhân viên")
    try:
        synced, reassigned_from = await _sync_employee_discord_identity(
            session,
            user,
            employee,
            payload.discord_user_id,
            overwrite=payload.overwrite_discord,
        )
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Discord ID đã được gán cho hồ sơ hoặc tài khoản khác"
        ) from exc
    return _serialize_employee(
        employee, discord_user_id=synced, reassigned_from=reassigned_from
    )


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


@router.get("/{employee_id}/contracts", response_model=list[EmployeeContractResponse])
async def get_employee_contracts(
    employee_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[EmployeeContractResponse]:
    employee = await _employee_in_scope(session, user, employee_id, "hr.contract.read")
    contracts = list(
        (
            await session.scalars(
                select(EmployeeContract)
                .where(EmployeeContract.employee_id == employee.id)
                .order_by(EmployeeContract.start_date.desc(), EmployeeContract.contract_no)
            )
        ).all()
    )
    await _audit_detail_read(session, user, employee, "employee_contracts_read", len(contracts))
    await session.commit()
    return [
        EmployeeContractResponse(
            id=contract.id,
            contract_no=contract.contract_no,
            contract_type=contract.contract_type,
            start_date=contract.start_date,
            end_date=contract.end_date,
            position=contract.position,
            status=contract.status,
            has_file=bool(contract.file_path),
        )
        for contract in contracts
    ]


@router.get("/{employee_id}/leave-balances", response_model=list[EmployeeLeaveBalanceResponse])
async def get_employee_leave_balances(
    employee_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[EmployeeLeaveBalanceResponse]:
    employee = await _employee_in_scope(session, user, employee_id, "hr.leave.read")
    balances = list(
        (
            await session.scalars(
                select(LeaveBalance)
                .where(LeaveBalance.employee_id == employee.id)
                .order_by(LeaveBalance.year.desc())
            )
        ).all()
    )
    await _audit_detail_read(session, user, employee, "employee_leave_balances_read", len(balances))
    await session.commit()
    return [
        EmployeeLeaveBalanceResponse(
            year=balance.year,
            entitled_days=balance.entitled_days,
            used_days=balance.used_days,
            remaining_days=balance.remaining_days,
        )
        for balance in balances
    ]


@router.get("/{employee_id}/leave-requests", response_model=list[EmployeeLeaveRequestResponse])
async def get_employee_leave_requests(
    employee_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[EmployeeLeaveRequestResponse]:
    employee = await _employee_in_scope(session, user, employee_id, "hr.leave.read")
    requests = list(
        (
            await session.scalars(
                select(LeaveRequest)
                .where(LeaveRequest.employee_id == employee.id)
                .order_by(LeaveRequest.start_date.desc(), LeaveRequest.id)
                .limit(200)
            )
        ).all()
    )
    await _audit_detail_read(session, user, employee, "employee_leave_requests_read", len(requests))
    await session.commit()
    return [
        EmployeeLeaveRequestResponse(
            id=request.id,
            start_date=request.start_date,
            end_date=request.end_date,
            start_session=request.start_session,
            end_session=request.end_session,
            days=request.days,
            reason=request.reason,
            status=request.status,
            created_by=request.created_by,
            notification_status=request.notification_status,
            notified_at=request.notified_at,
        )
        for request in requests
    ]


@router.get("/{employee_id}/compensation", response_model=list[EmployeeCompensationResponse])
async def get_employee_compensation(
    employee_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[EmployeeCompensationResponse]:
    employee = await _employee_in_scope(session, user, employee_id, "hr.salary.read")
    rows = list(
        (
            await session.scalars(
                select(EmployeeCompensation)
                .where(EmployeeCompensation.employee_id == employee.id)
                .order_by(EmployeeCompensation.effective_from.desc())
            )
        ).all()
    )
    await _audit_detail_read(session, user, employee, "employee_compensation_read", len(rows))
    await session.commit()
    return [_serialize_compensation(row) for row in rows]


@router.get("/{employee_id}/telegram-status", response_model=EmployeeTelegramStatusResponse)
async def get_employee_telegram_status(
    employee_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> EmployeeTelegramStatusResponse:
    employee = await _employee_in_scope(session, user, employee_id, "hr.profile.read")
    linked = await session.scalar(
        select(User.id)
        .where(User.employee_id == employee.id, User.telegram_user_id.is_not(None))
        .limit(1)
    )
    await _audit_detail_read(
        session, user, employee, "employee_telegram_status_read", int(bool(linked))
    )
    await session.commit()
    return EmployeeTelegramStatusResponse(linked=bool(linked))


@router.get("/{employee_id}/discord-status", response_model=EmployeeTelegramStatusResponse)
async def get_employee_discord_status(
    employee_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> EmployeeTelegramStatusResponse:
    employee = await _employee_in_scope(session, user, employee_id, "hr.profile.read")
    linked = await session.scalar(
        select(User.id)
        .where(User.employee_id == employee.id, User.discord_user_id.is_not(None))
        .limit(1)
    )
    await _audit_detail_read(
        session, user, employee, "employee_discord_status_read", int(bool(linked))
    )
    await session.commit()
    return EmployeeTelegramStatusResponse(linked=bool(linked))


@router.post("", response_model=EmployeeResponse, status_code=status.HTTP_201_CREATED)
async def create_employee(
    payload: EmployeeCreate,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> EmployeeResponse:
    await require_permission(session, user, "hr.employee.write")
    await _validate_references(
        session,
        company_id=payload.company_id,
        department_id=payload.department_id,
        manager_id=payload.manager_id,
    )
    employee_code = payload.employee_code.strip()
    full_name = payload.full_name.strip()
    if not employee_code or not full_name:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Mã và tên nhân viên không được để trống"
        )
    key = _require_encryption_key()
    protected_name = protect_full_name(full_name, key)
    normalized_personal_email = _normalize_email(payload.personal_email)
    protected_personal_email = (
        protect_email(normalized_personal_email, key) if normalized_personal_email else None
    )
    protected_phone = (
        protect_phone(payload.phone, key) if payload.phone and payload.phone.strip() else None
    )
    employee = Employee(
        employee_code=employee_code,
        full_name=protected_name.masked,
        full_name_enc=protected_name.encrypted,
        full_name_hmac=protected_name.hmac,
        dob=payload.dob,
        gender=payload.gender,
        work_email=_normalize_email(payload.work_email),
        personal_email=protected_personal_email.masked if protected_personal_email else None,
        personal_email_enc=protected_personal_email.encrypted if protected_personal_email else None,
        personal_email_hmac=protected_personal_email.hmac if protected_personal_email else None,
        phone=protected_phone.masked if protected_phone else None,
        phone_enc=protected_phone.encrypted if protected_phone else None,
        company_id=payload.company_id,
        department_id=payload.department_id,
        position=payload.position,
        manager_id=payload.manager_id,
        initial_type=payload.initial_type,
        employment_tier=payload.employment_tier,
        labor_relation_type=payload.labor_relation_type,
        hire_date=payload.hire_date,
        current_assignment_effective_date=payload.current_assignment_effective_date,
        confirmation_source_url=payload.confirmation_source_url,
        form_respondent_email=_normalize_email(payload.form_respondent_email),
        termination_date=payload.termination_date,
        status=payload.status,
        national_id_enc=_encrypt_optional(payload.national_id, key),
        cccd_issue_date=payload.cccd_issue_date,
        address="[REDACTED]" if payload.address and payload.address.strip() else None,
        address_enc=_encrypt_optional(payload.address, key),
        permanent_address_enc=_encrypt_optional(payload.permanent_address, key),
        temporary_address_enc=_encrypt_optional(payload.temporary_address, key),
        emergency_contact_name_enc=_encrypt_optional(payload.emergency_contact_name, key),
        emergency_contact_relation=payload.emergency_contact_relation,
        emergency_contact_phone_enc=_encrypt_optional(payload.emergency_contact_phone, key),
        hust_student_id=payload.hust_student_id,
        yunatt_employee_id=payload.yunatt_employee_id,
        notion_email=_normalize_email(payload.notion_email),
        discord_username=payload.discord_username,
        facebook_url=payload.facebook_url,
        row_version=1,
        notes=payload.notes,
    )
    session.add(employee)
    try:
        await session.flush()
        if payload.discord_user_id is not None:
            linked_discord_str, reassigned_from = await _sync_employee_discord_identity(
                session,
                user,
                employee,
                payload.discord_user_id,
                overwrite=payload.overwrite_discord,
            )
        else:
            linked_discord_str, reassigned_from = None, None
        initial_fields: dict[str, object] = {
            "employee_code": employee.employee_code,
            "full_name": employee.full_name,
            "dob": employee.dob,
            "gender": employee.gender,
            "work_email": employee.work_email,
            "personal_email": employee.personal_email,
            "phone": employee.phone,
            "company_id": employee.company_id,
            "department_id": employee.department_id,
            "position": employee.position,
            "manager_id": employee.manager_id,
            "hire_date": employee.hire_date,
            "termination_date": employee.termination_date,
            "status": employee.status,
            "national_id": employee.national_id_enc,
            "address": employee.address_enc,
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
                        if field_name in REDACTED_HISTORY_FIELDS and value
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
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Mã nhân viên, email hoặc Discord ID đã tồn tại"
        ) from exc
    return _serialize_employee(
        employee, discord_user_id=linked_discord_str, reassigned_from=reassigned_from
    )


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
    has_discord_update = "discord_user_id" in updates
    discord_update_value = updates.pop("discord_user_id", None)
    overwrite_discord = bool(updates.pop("overwrite_discord", False))
    merged_status = updates.get("status", employee.status)
    merged_termination_date = updates.get("termination_date", employee.termination_date)
    _validate_termination(merged_status, merged_termination_date)
    company_id = updates.get("company_id", employee.company_id)
    manager_id = updates.get("manager_id", employee.manager_id)
    department_id = updates.get("department_id", employee.department_id)
    await _validate_references(
        session,
        company_id=company_id,
        department_id=department_id,
        manager_id=manager_id,
        employee_id=employee.id,
    )

    key = _require_encryption_key()
    old_status = employee.status
    changed_any = False
    for field, value in updates.items():
        if field == "full_name":
            old_masked = employee.full_name
            old_plain = reveal_field(employee.full_name_enc, employee.full_name, key)
            cleaned = value.strip() if isinstance(value, str) else ""
            if not cleaned:
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_CONTENT, "Tên nhân viên không được để trống"
                )
            protected = protect_full_name(cleaned, key)
            employee.full_name = protected.masked
            employee.full_name_enc = protected.encrypted
            employee.full_name_hmac = protected.hmac
            if old_plain != cleaned:
                changed_any = True
                session.add(
                    EmployeeHistory(
                        employee_id=employee.id,
                        field_name="full_name",
                        old_value=old_masked,
                        new_value=protected.masked,
                        changed_by=user.id,
                    )
                )
            continue
        if field == "phone":
            old_phone_masked = employee.phone
            old_plain = reveal_field(employee.phone_enc, employee.phone, key)
            cleaned_phone = value.strip() if isinstance(value, str) and value.strip() else None
            if cleaned_phone:
                protected_phone = protect_phone(cleaned_phone, key)
                employee.phone = protected_phone.masked
                employee.phone_enc = protected_phone.encrypted
            else:
                employee.phone = None
                employee.phone_enc = None
            if old_plain != cleaned_phone:
                changed_any = True
                session.add(
                    EmployeeHistory(
                        employee_id=employee.id,
                        field_name="phone",
                        old_value=old_phone_masked,
                        new_value=employee.phone,
                        changed_by=user.id,
                    )
                )
            continue
        if field == "personal_email":
            old_email_masked = employee.personal_email
            old_plain = reveal_field(employee.personal_email_enc, employee.personal_email, key)
            normalized = _normalize_email(value)
            if normalized:
                protected_email = protect_email(normalized, key)
                employee.personal_email = protected_email.masked
                employee.personal_email_enc = protected_email.encrypted
                employee.personal_email_hmac = protected_email.hmac
            else:
                employee.personal_email = None
                employee.personal_email_enc = None
                employee.personal_email_hmac = None
            if old_plain != normalized:
                changed_any = True
                session.add(
                    EmployeeHistory(
                        employee_id=employee.id,
                        field_name="personal_email",
                        old_value=old_email_masked,
                        new_value=employee.personal_email,
                        changed_by=user.id,
                    )
                )
            continue
        if field in REDACTED_HISTORY_FIELDS:
            enc_attr = f"{field}_enc"
            old_enc = getattr(employee, enc_attr)
            new_enc = _encrypt_optional(value, key)
            setattr(employee, enc_attr, new_enc)
            if field == "address":
                employee.address = "[REDACTED]" if new_enc else None
            if old_enc != new_enc:
                changed_any = True
                session.add(
                    EmployeeHistory(
                        employee_id=employee.id,
                        field_name=field,
                        old_value="[REDACTED]" if old_enc else None,
                        new_value="[REDACTED]" if new_enc else None,
                        changed_by=user.id,
                    )
                )
            continue
        old_value = getattr(employee, field)
        new_value = (
            _normalize_email(value)
            if field in {"work_email", "form_respondent_email", "notion_email"}
            else value
        )
        setattr(employee, field, new_value)
        if old_value != new_value:
            changed_any = True
            session.add(
                EmployeeHistory(
                    employee_id=employee.id,
                    field_name=field,
                    old_value=_history_value(old_value),
                    new_value=_history_value(new_value),
                    changed_by=user.id,
                )
            )
    if changed_any:
        employee.row_version = (employee.row_version or 1) + 1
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
            linked_user = await session.scalar(select(User).where(User.employee_id == employee.id))
            if linked_user is not None:
                linked_user.is_active = False
        if has_discord_update:
            discord_id_str, reassigned_from = await _sync_employee_discord_identity(
                session,
                user,
                employee,
                discord_update_value,
                overwrite=overwrite_discord,
            )
        else:
            linked_discord = await session.scalar(
                select(User.discord_user_id).where(User.employee_id == employee.id)
            )
            discord_id_str = str(linked_discord) if linked_discord is not None else None
            reassigned_from = None
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Email hoặc Discord ID đã được gán cho nhân viên khác"
        ) from exc
    return _serialize_employee(
        employee, discord_user_id=discord_id_str, reassigned_from=reassigned_from
    )


def _require_encryption_key() -> str:
    key = get_settings().field_encryption_key.get_secret_value()
    if not key:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Mã hóa hồ sơ chưa sẵn sàng; kiểm tra FIELD_ENCRYPTION_KEY",
        )
    return key


def _encrypt_optional(value: str | None, key: str) -> str | None:
    if value is None or not value.strip():
        return None
    try:
        return encrypt_field(value.strip(), key)
    except EncryptionError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Mã hóa hồ sơ chưa sẵn sàng; kiểm tra FIELD_ENCRYPTION_KEY",
        ) from exc


def _serialize_employee(
    employee: Employee,
    *,
    discord_user_id: str | None = None,
    reassigned_from: str | None = None,
) -> EmployeeResponse:
    key = get_settings().field_encryption_key.get_secret_value()
    try:
        full_name = (
            reveal_field(employee.full_name_enc, employee.full_name, key) or employee.full_name
        )
        personal_email = reveal_field(employee.personal_email_enc, employee.personal_email, key)
        phone = reveal_field(employee.phone_enc, employee.phone, key)
        national_id = reveal_field(employee.national_id_enc, None, key)
        address = reveal_field(employee.address_enc, employee.address, key)
        permanent_address = reveal_field(employee.permanent_address_enc, None, key)
        temporary_address = reveal_field(employee.temporary_address_enc, None, key)
        emergency_contact_name = reveal_field(employee.emergency_contact_name_enc, None, key)
        emergency_contact_phone = reveal_field(employee.emergency_contact_phone_enc, None, key)
    except EncryptionError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Không thể giải mã dữ liệu hồ sơ; kiểm tra FIELD_ENCRYPTION_KEY",
        ) from exc
    return EmployeeResponse(
        id=employee.id,
        employee_code=employee.employee_code,
        full_name=full_name,
        full_name_masked=employee.full_name,
        dob=employee.dob,
        gender=employee.gender,
        work_email=employee.work_email,
        personal_email=personal_email,
        phone=phone,
        company_id=employee.company_id,
        department_id=employee.department_id,
        position=employee.position,
        manager_id=employee.manager_id,
        initial_type=employee.initial_type,
        employment_tier=employee.employment_tier,
        labor_relation_type=employee.labor_relation_type,
        hire_date=employee.hire_date,
        current_assignment_effective_date=employee.current_assignment_effective_date,
        confirmation_source_url=employee.confirmation_source_url,
        form_respondent_email=employee.form_respondent_email,
        termination_date=employee.termination_date,
        status=employee.status,
        national_id=national_id,
        cccd_issue_date=employee.cccd_issue_date,
        address=address,
        permanent_address=permanent_address,
        temporary_address=temporary_address,
        emergency_contact_name=emergency_contact_name,
        emergency_contact_relation=employee.emergency_contact_relation,
        emergency_contact_phone=emergency_contact_phone,
        hust_student_id=employee.hust_student_id,
        yunatt_employee_id=employee.yunatt_employee_id,
        notion_email=employee.notion_email,
        discord_username=employee.discord_username,
        discord_user_id=discord_user_id,
        reassigned_from=reassigned_from,
        facebook_url=employee.facebook_url,
        row_version=employee.row_version or 1,
        notes=employee.notes,
    )


async def _validate_references(
    session: AsyncSession,
    *,
    company_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None,
    manager_id: uuid.UUID | None,
    employee_id: uuid.UUID | None = None,
) -> None:
    if company_id is not None and await session.get(Company, company_id) is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Công ty không tồn tại")
    if department_id is not None and await session.get(Department, department_id) is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Phòng ban không tồn tại")
    if manager_id is None:
        return
    seen = {employee_id} if employee_id else set()
    current_id: uuid.UUID | None = manager_id
    while current_id is not None:
        if current_id in seen:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY, "Quản lý không được tạo vòng lặp"
            )
        seen.add(current_id)
        manager = await session.get(Employee, current_id)
        if manager is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Quản lý không tồn tại")
        current_id = manager.manager_id


async def _employee_in_scope(
    session: AsyncSession,
    user: User,
    employee_id: uuid.UUID,
    permission_code: str,
) -> Employee:
    employee = await session.get(Employee, employee_id)
    if employee is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy hồ sơ nhân viên")
    await require_permission(
        session,
        user,
        permission_code,
        employee_id=employee.id,
        department_id=employee.department_id,
    )
    return employee


async def _audit_detail_read(
    session: AsyncSession,
    user: User,
    employee: Employee,
    action: str,
    count: int,
) -> None:
    await append_audit(
        session,
        actor_user_id=user.id,
        action=action,
        object_type="employee",
        object_id=str(employee.id),
        metadata={"count": count},
        ip_or_channel="dashboard",
    )


def _serialize_compensation(
    row: EmployeeCompensation,
) -> EmployeeCompensationResponse:
    key = get_settings().field_encryption_key.get_secret_value()
    try:
        base_salary = Decimal(decrypt_field(row.base_salary_enc, key))
        if row.allowances_enc == "{}":
            allowances_data: object = {}
        else:
            allowances_plaintext = decrypt_field(row.allowances_enc, key)
            allowances_data = json.loads(
                allowances_plaintext,
                parse_float=Decimal,
                parse_int=Decimal,
                parse_constant=_reject_json_constant,
            )
        if not isinstance(allowances_data, dict):
            raise InvalidOperation("Allowances must be a JSON object")
        allowances: dict[str, Decimal] = {}
        for name, value in allowances_data.items():
            if not isinstance(value, Decimal):
                raise InvalidOperation("Allowance values must be JSON numbers")
            allowances[str(name)] = value
        if not base_salary.is_finite() or any(
            not amount.is_finite() for amount in allowances.values()
        ):
            raise InvalidOperation("Compensation values must be finite numbers")
    except (EncryptionError, InvalidOperation, ValueError, TypeError) as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Không thể giải mã dữ liệu lương; kiểm tra FIELD_ENCRYPTION_KEY và dữ liệu đã mã hóa",
        ) from exc
    return EmployeeCompensationResponse(
        id=row.id,
        base_salary=base_salary,
        allowances=allowances,
        currency=row.currency,
        effective_from=row.effective_from,
    )


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON number: {value}")


def _normalize_email(value: str | None) -> str | None:
    return value.strip().casefold() if value else None


def _history_value(value: object) -> str | None:
    if isinstance(value, date | datetime):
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
