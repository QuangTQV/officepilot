from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.api.dependencies import get_current_user, require_permission
from apps.core.app.db import get_db
from apps.core.app.models.hr import Department, User
from apps.core.app.schemas.departments import DepartmentCreate, DepartmentResponse
from apps.core.app.services.audit import append_audit

router = APIRouter(prefix="/departments", tags=["departments"])


@router.get("", response_model=list[DepartmentResponse])
async def list_departments(
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[DepartmentResponse]:
    await require_permission(session, user, "hr.profile.read")
    departments = list((await session.scalars(select(Department).order_by(Department.name))).all())
    await session.commit()
    return [
        DepartmentResponse(id=row.id, name=row.name, parent_id=row.parent_id) for row in departments
    ]


@router.post("", response_model=DepartmentResponse, status_code=status.HTTP_201_CREATED)
async def create_department(
    payload: DepartmentCreate,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> DepartmentResponse:
    await require_permission(session, user, "hr.employee.write")
    if payload.parent_id is not None and await session.get(Department, payload.parent_id) is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Phòng ban cha không tồn tại")
    name = payload.name.strip()
    if not name:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "Tên phòng ban không được để trống"
        )
    department = Department(name=name, parent_id=payload.parent_id)
    session.add(department)
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Tên phòng ban đã tồn tại") from exc
    await append_audit(
        session,
        actor_user_id=user.id,
        action="department_created",
        object_type="department",
        object_id=str(department.id),
        metadata={"name": department.name},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return DepartmentResponse(
        id=department.id, name=department.name, parent_id=department.parent_id
    )
