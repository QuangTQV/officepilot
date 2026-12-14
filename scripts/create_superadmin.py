import asyncio
import getpass
import re

from argon2 import PasswordHasher
from sqlalchemy import func, select

from apps.core.app.db import SessionLocal
from apps.core.app.models.hr import Role, User
from apps.core.app.services.audit import append_audit


async def main() -> None:
    username = input("Superadmin username: ").strip().casefold()
    if not re.fullmatch(r"[a-z0-9._-]{3,120}", username):
        raise SystemExit(
            "Username phải có 3–120 ký tự: chữ thường, số, dấu chấm, gạch ngang hoặc gạch dưới."
        )
    password = getpass.getpass("Superadmin password (ít nhất 12 ký tự): ")
    confirmation = getpass.getpass("Nhập lại mật khẩu: ")
    if len(password) < 12 or password != confirmation:
        raise SystemExit("Mật khẩu không khớp hoặc ngắn hơn 12 ký tự.")

    async with SessionLocal() as session:
        role = await session.scalar(select(Role).where(Role.code == "superadmin"))
        if role is None:
            raise SystemExit("Chưa có role seed. Hãy chạy scripts/seed_rbac.py trước.")
        existing_admins = await session.scalar(
            select(func.count(User.id)).where(
                User.role_id == role.id,
                User.is_active.is_(True),
            )
        )
        if existing_admins:
            raise SystemExit("Đã có Superadmin hoạt động. Hãy tạo thêm tài khoản qua Dashboard.")
        if (
            await session.scalar(select(User.id).where(User.dashboard_username == username))
            is not None
        ):
            raise SystemExit("Tên đăng nhập đã tồn tại.")
        user = User(
            dashboard_username=username,
            password_hash=PasswordHasher().hash(password),
            role_id=role.id,
            is_active=True,
        )
        session.add(user)
        await session.flush()
        await append_audit(
            session,
            action="superadmin_bootstrapped",
            object_type="user",
            object_id=str(user.id),
            metadata={"username": username},
            ip_or_channel="local_cli",
        )
        await session.commit()
    print("Superadmin đã được tạo.")


if __name__ == "__main__":
    asyncio.run(main())
