from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.models.hr import Permission, Role, RolePermission

ROLE_DEFINITIONS = {
    "superadmin": ("Superadmin", "Quản trị hệ thống"),
    "ceo": ("CEO", "Lãnh đạo cao nhất"),
    "deputy_director": ("Phó giám đốc", "Lãnh đạo theo phạm vi được giao"),
    "accountant": ("Kế toán", "Tra cứu lương và hợp đồng theo quyền"),
    "hr": ("HR", "Nghiệp vụ nhân sự"),
    "employee": ("Nhân viên", "Tra cứu dữ liệu cá nhân và chính sách"),
}

PERMISSION_DEFINITIONS = {
    "chat.employee_bot.use": ("Dùng Employee Bot", "none", "low"),
    "chat.executive_bot.use": ("Dùng Executive Bot", "none", "low"),
    "hr.profile.read": ("Xem hồ sơ nhân viên", "self/department/all", "medium"),
    "hr.contract.read": ("Xem hợp đồng", "self/department/all", "medium"),
    "hr.leave.read": ("Xem phép và đơn nghỉ", "self/department/all", "low"),
    "hr.salary.read": ("Xem lương và phụ cấp", "self/department/all", "high"),
    "hr.employee.write": ("Tạo và cập nhật hồ sơ", "all", "medium"),
    "rbac.manage": ("Quản lý vai trò và quyền", "all", "high"),
    "docs.upload": ("Tải tài liệu HR", "none", "medium"),
    "docs.read": ("Đọc tài liệu và Wiki", "document", "low"),
    "docs.update_hr_data": ("Duyệt cập nhật HR từ tài liệu", "all", "high"),
    "docs.conflict.decide": ("Quyết định xung đột tài liệu", "all", "high"),
    "structured_data.read": ("Truy vấn dữ liệu bảng đã duyệt", "all", "high"),
    "structured_data.manage": ("Tải lên và duyệt dữ liệu bảng", "all", "high"),
    "leave.verify.resolve": ("Xử lý xác minh nghỉ phép", "all", "medium"),
    "email.send": ("Gửi email trả lời từ hòm thư HR (cần xác nhận)", "none", "high"),
    "leave.request.submit": ("Gửi yêu cầu nghỉ phép của bản thân", "self", "low"),
    "hr.handoff.request": ("Nhờ trợ lý chuyển yêu cầu cho HR", "none", "low"),
    "attendance.exception.submit": (
        "Báo đi muộn, về sớm, vắng mặt của bản thân",
        "self",
        "low",
    ),
    "attendance.exception.read": (
        "Xem đi muộn, về sớm, vắng mặt",
        "self/department/all",
        "low",
    ),
    "tasks.recurring.manage": ("Quản lý và nhận nhắc việc định kỳ HCNS", "none", "low"),
    "attendance.exception.manage": (
        "Xác nhận đi muộn, về sớm, vắng mặt",
        "department/all",
        "medium",
    ),
    "chat.files.read": ("Gửi file trong chat để trợ lý đọc, phân tích", "none", "low"),
    "hr.handoff.manage": ("Xử lý yêu cầu được chuyển cho HR", "department/all", "medium"),
    "announcement.send": (
        "Gửi thông báo cho nhân viên qua chat (cần xác nhận)",
        "department/all",
        "medium",
    ),
    "documents.generate": (
        "Soạn giấy tờ từ mẫu Word qua chat (cần xác nhận)",
        "self/department/all",
        "medium",
    ),
    "documents.template.manage": ("Đăng ký, bật/tắt mẫu giấy tờ Word", "all", "high"),
    "sheets.import": ("Nhập dữ liệu Sheets", "all", "high"),
    "desktop.files.read": ("Đọc file trên máy HR", "none", "medium"),
    "desktop.files.write": ("Ghi file trên máy HR", "none", "high"),
    "desktop.office.process": ("Xử lý Office và PDF", "none", "medium"),
    "desktop.web.operate": ("Thao tác web được duyệt", "whitelist", "high"),
    "contract.create": ("Tạo hợp đồng", "all", "high"),
    "contract.print": ("In hợp đồng", "none", "high"),
    "documents.print": ("In tài liệu trên máy HR", "none", "high"),
    "system.monitor": ("Theo dõi vận hành", "none", "medium"),
    "system.backup.manage": ("Quản lý sao lưu", "none", "high"),
    "audit.read": ("Đọc nhật ký audit", "none", "high"),
    "system.llm.manage": ("Quản lý cấu hình LLM", "none", "high"),
    "system.mcp.manage": ("Quản lý máy chủ MCP", "none", "high"),
}

# Values are (permission code, default scope). Each role is independent.
ROLE_PERMISSION_DEFAULTS: dict[str, tuple[tuple[str, str], ...]] = {
    "superadmin": (
        ("documents.generate", "all"),
        ("documents.template.manage", "all"),
        ("announcement.send", "all"),
        ("chat.employee_bot.use", "none"),
        ("chat.executive_bot.use", "none"),
        ("hr.profile.read", "all"),
        ("hr.contract.read", "all"),
        ("hr.leave.read", "all"),
        ("leave.request.submit", "self"),
        ("hr.handoff.request", "none"),
        ("attendance.exception.submit", "self"),
        ("attendance.exception.read", "all"),
        ("attendance.exception.manage", "all"),
        ("tasks.recurring.manage", "none"),
        ("chat.files.read", "none"),
        ("hr.employee.write", "all"),
        ("rbac.manage", "all"),
        ("docs.upload", "none"),
        ("docs.read", "document"),
        ("docs.update_hr_data", "all"),
        ("structured_data.read", "all"),
        ("structured_data.manage", "all"),
        ("leave.verify.resolve", "all"),
        ("email.send", "none"),
        ("hr.handoff.manage", "all"),
        ("sheets.import", "all"),
        ("system.monitor", "none"),
        ("system.backup.manage", "none"),
        ("audit.read", "none"),
        ("system.llm.manage", "none"),
        ("system.mcp.manage", "none"),
    ),
    "ceo": (
        ("documents.generate", "all"),
        ("announcement.send", "all"),
        ("chat.executive_bot.use", "none"),
        ("hr.profile.read", "all"),
        ("hr.contract.read", "all"),
        ("hr.leave.read", "all"),
        ("leave.request.submit", "self"),
        ("hr.handoff.request", "none"),
        ("attendance.exception.submit", "self"),
        ("attendance.exception.read", "all"),
        ("chat.files.read", "none"),
        ("hr.salary.read", "all"),
        ("docs.read", "document"),
        ("structured_data.read", "all"),
        ("structured_data.manage", "all"),
        ("docs.conflict.decide", "all"),
        ("desktop.files.read", "none"),
        ("desktop.files.write", "none"),
        ("desktop.office.process", "none"),
        ("desktop.web.operate", "whitelist"),
        ("contract.create", "all"),
        ("contract.print", "none"),
        ("documents.print", "none"),
    ),
    "deputy_director": (
        ("documents.generate", "department"),
        ("announcement.send", "department"),
        ("chat.executive_bot.use", "none"),
        ("hr.profile.read", "department"),
        ("hr.contract.read", "department"),
        ("hr.leave.read", "department"),
        ("leave.request.submit", "self"),
        ("hr.handoff.request", "none"),
        ("attendance.exception.submit", "self"),
        ("attendance.exception.read", "department"),
        ("chat.files.read", "none"),
        ("hr.salary.read", "department"),
        ("docs.read", "document"),
        ("docs.conflict.decide", "all"),
    ),
    "accountant": (
        ("documents.generate", "self"),
        ("chat.executive_bot.use", "none"),
        ("hr.profile.read", "department"),
        ("hr.contract.read", "all"),
        ("hr.leave.read", "department"),
        ("leave.request.submit", "self"),
        ("hr.handoff.request", "none"),
        ("attendance.exception.submit", "self"),
        ("attendance.exception.read", "department"),
        ("chat.files.read", "none"),
        ("hr.salary.read", "all"),
        ("docs.read", "document"),
    ),
    "hr": (
        ("documents.generate", "all"),
        ("documents.template.manage", "all"),
        ("announcement.send", "all"),
        ("chat.executive_bot.use", "none"),
        ("hr.profile.read", "all"),
        ("hr.contract.read", "all"),
        ("hr.leave.read", "all"),
        ("leave.request.submit", "self"),
        ("hr.handoff.request", "none"),
        ("attendance.exception.submit", "self"),
        ("attendance.exception.read", "all"),
        ("attendance.exception.manage", "all"),
        ("tasks.recurring.manage", "none"),
        ("chat.files.read", "none"),
        ("docs.upload", "none"),
        ("docs.read", "document"),
        ("structured_data.read", "all"),
        ("structured_data.manage", "all"),
        ("docs.update_hr_data", "all"),
        ("leave.verify.resolve", "all"),
        ("email.send", "none"),
        ("hr.handoff.manage", "all"),
        ("sheets.import", "all"),
        ("desktop.files.read", "none"),
        ("desktop.files.write", "none"),
        ("desktop.office.process", "none"),
        ("contract.create", "all"),
        ("contract.print", "none"),
        ("documents.print", "none"),
    ),
    "employee": (
        ("documents.generate", "self"),
        ("chat.employee_bot.use", "none"),
        ("hr.profile.read", "self"),
        ("hr.contract.read", "self"),
        ("hr.leave.read", "self"),
        ("leave.request.submit", "self"),
        ("hr.handoff.request", "none"),
        ("attendance.exception.submit", "self"),
        ("attendance.exception.read", "self"),
        ("chat.files.read", "none"),
        ("hr.salary.read", "self"),
        ("docs.read", "document"),
    ),
}


async def seed_rbac(session: AsyncSession) -> None:
    roles: dict[str, Role] = {}
    for code, (name, description) in ROLE_DEFINITIONS.items():
        role = await session.scalar(select(Role).where(Role.code == code))
        if role is None:
            role = Role(code=code, name=name, description=description)
            session.add(role)
            await session.flush()
        roles[code] = role

    permissions: dict[str, Permission] = {}
    for code, (description, scope_type, risk_level) in PERMISSION_DEFINITIONS.items():
        permission = await session.scalar(select(Permission).where(Permission.code == code))
        if permission is None:
            permission = Permission(
                code=code,
                description=description,
                scope_type=scope_type,
                risk_level=risk_level,
            )
            session.add(permission)
            await session.flush()
        permissions[code] = permission

    for role_code, grants in ROLE_PERMISSION_DEFAULTS.items():
        role = roles[role_code]
        for permission_code, scope in grants:
            permission = permissions[permission_code]
            existing = await session.scalar(
                select(RolePermission).where(
                    RolePermission.role_id == role.id,
                    RolePermission.permission_id == permission.id,
                )
            )
            if existing is None:
                session.add(
                    RolePermission(role_id=role.id, permission_id=permission.id, scope=scope)
                )
    await session.flush()
