"""Changes the assistant prepares and the sender confirms with a one-time code.

The assistant only drafts an action. The payload is stored encrypted with an HMAC; on
confirmation exactly that payload runs, after permissions and the target's state are
checked again. Kinds:

* ``cancel_request``: withdraw one of the sender's own requests (a leave request still
  waiting for HR, an attendance report HR has not reviewed, a scheduled reminder), or ask
  HR to cancel an approved leave (HR decides on the Dashboard; balances are never touched
  here).
* ``handoff_reply``: HR answers a request handed over to HR; the employee is notified.
* ``announcement``: HR sends a message to every linked employee in its scope.
* ``document``: fill a registered Word template and send the file back to the chat.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import uuid
from datetime import UTC, date, datetime, timedelta
from pathlib import Path, PureWindowsPath
from typing import Any

import httpx
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.config import get_settings
from apps.core.app.models.actions import AgentAction, ChatOutbox
from apps.core.app.models.assistant import HrHandoff
from apps.core.app.models.email import VerificationItem
from apps.core.app.models.hr import (
    AttendanceException,
    DocumentTemplate,
    Employee,
    LeaveRequest,
    User,
    UserScopeDepartment,
)
from apps.core.app.rbac.authorize import authorize
from apps.core.app.security.crypto import decrypt_field, encrypt_field
from apps.core.app.services import (
    company_events,
    desktop_client,
    direct_messages,
    hr_documents,
    hr_handoffs,
)
from apps.core.app.services.audit import append_audit
from apps.core.app.services.leave_submissions import describe_period

CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
ACTION_TTL = timedelta(minutes=15)
MAX_PENDING_PER_USER = 5
ANNOUNCE_PERMISSION = "announcement.send"
MAX_ANNOUNCEMENT_CHARS = 1500
MAX_ANNOUNCEMENT_RECIPIENTS = 500
CANCEL_LEAVE_REASON_CODE = "LEAVE_CANCELLATION_REQUIRES_HR"
CANCEL_TARGETS = ("leave_submission", "approved_leave", "attendance", "reminder")


class ActionError(ValueError):
    """A problem the sender can act on; the message is safe to show them."""


class ActionNotFound(LookupError):
    pass


def _app_key() -> bytes:
    key = get_settings().app_secret_key.get_secret_value().encode()
    if len(key) < 32:
        raise ActionError("Hệ thống chưa cấu hình khóa xác nhận.")
    return key


def _field_key() -> str:
    key = get_settings().field_encryption_key.get_secret_value()
    if not key:
        raise ActionError("Hệ thống chưa cấu hình khóa mã hóa.")
    return key


def code_hash(code: str) -> str:
    return hmac.new(_app_key(), f"action-code:{code.upper()}".encode(), hashlib.sha256).hexdigest()


def payload_hash(item: AgentAction) -> str:
    material = json.dumps(
        {
            "id": str(item.id),
            "kind": item.kind,
            "user_id": str(item.user_id),
            "platform": item.platform,
            "platform_user_id": item.platform_user_id,
            "payload_enc": item.payload_enc,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hmac.new(_app_key(), material.encode(), hashlib.sha256).hexdigest()


def read_payload(item: AgentAction) -> dict[str, Any]:
    return json.loads(decrypt_field(item.payload_enc, _field_key()))


def _check_identity(user: User, platform: str | None, platform_user_id: int | None) -> None:
    if platform not in {"telegram", "discord"} or not platform_user_id:
        raise ActionError("Chỉ thực hiện được từ Telegram hoặc Discord đã liên kết.")
    expected = user.telegram_user_id if platform == "telegram" else user.discord_user_id
    if expected != platform_user_id:
        raise ActionError("Tài khoản chat không khớp với người gửi.")


async def prepare_action(
    session: AsyncSession,
    user: User,
    kind: str,
    payload: dict[str, Any],
    summary: str,
    *,
    platform: str | None,
    platform_user_id: int | None,
) -> dict[str, Any]:
    _check_identity(user, platform, platform_user_id)
    now = datetime.now(UTC)
    pending = await session.scalar(
        select(func.count())
        .select_from(AgentAction)
        .where(
            AgentAction.user_id == user.id,
            AgentAction.status == "awaiting_confirmation",
            AgentAction.expires_at > now,
        )
    )
    if (pending or 0) >= MAX_PENDING_PER_USER:
        raise ActionError("Bạn có vài thao tác chưa xác nhận; hãy xác nhận hoặc hủy trước.")
    code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
    item = AgentAction(
        id=uuid.uuid4(),
        kind=kind,
        user_id=user.id,
        platform=platform,
        platform_user_id=platform_user_id,
        payload_enc=encrypt_field(
            json.dumps({"payload": payload, "summary": summary}, ensure_ascii=False),
            _field_key(),
        ),
        payload_hash="",
        code_hash=code_hash(code),
        status="awaiting_confirmation",
        expires_at=now + ACTION_TTL,
    )
    item.payload_hash = payload_hash(item)
    session.add(item)
    await session.flush()
    await append_audit(
        session,
        actor_user_id=user.id,
        action="agent_action_prepared",
        object_type="agent_action",
        object_id=str(item.id),
        metadata={"kind": kind},
        ip_or_channel=f"{platform}_gateway",
    )
    command = "/confirm" if platform == "telegram" else "!confirm"
    return {
        "status": "awaiting_sender_confirmation",
        "summary": summary,
        "confirm_command": f"{command} {code}",
        "expires_in_minutes": int(ACTION_TTL.total_seconds() // 60),
    }


async def confirm_action(
    session: AsyncSession, user: User, platform: str, platform_user_id: int, code: str
) -> tuple[AgentAction, str]:
    """Run the stored action; returns it with a message for the sender."""
    item = await session.scalar(
        select(AgentAction)
        .where(AgentAction.code_hash == code_hash(code), AgentAction.user_id == user.id)
        .with_for_update()
    )
    if item is None or item.platform != platform or item.platform_user_id != platform_user_id:
        raise ActionNotFound
    if item.status != "awaiting_confirmation":
        if item.status == "cancelled":
            raise ActionError("Thao tác này đã bị hủy. Hãy nhắn lại nếu bạn vẫn cần.")
        if item.status == "expired":
            raise ActionError("Mã xác nhận đã hết hạn. Hãy nhắn lại để nhận mã mới.")
        raise ActionError("Thao tác này đã được xử lý trước đó.")
    now = datetime.now(UTC)
    item.code_hash = None
    if item.expires_at is None or item.expires_at <= now:
        item.status = "expired"
        raise ActionError("Mã xác nhận đã hết hạn. Hãy nhắn lại để nhận mã mới.")
    if not hmac.compare_digest(payload_hash(item), item.payload_hash):
        item.status = "failed"
        raise ActionError("Dữ liệu không còn hợp lệ. Hãy nhắn lại cho trợ lý.")
    payload = read_payload(item)["payload"]
    executor = EXECUTORS[item.kind]
    try:
        message = await executor(session, user, item, payload)
    except ActionError as exc:
        item.status = "failed"
        item.result_note = str(exc)[:500]
        await append_audit(
            session,
            actor_user_id=user.id,
            action="agent_action_failed",
            object_type="agent_action",
            object_id=str(item.id),
            metadata={"kind": item.kind},
            ip_or_channel=f"{platform}_gateway",
        )
        raise
    item.status = "done"
    item.confirmed_at = now
    item.expires_at = None
    item.result_note = message[:500]
    await append_audit(
        session,
        actor_user_id=user.id,
        action="agent_action_confirmed",
        object_type="agent_action",
        object_id=str(item.id),
        metadata={"kind": item.kind},
        ip_or_channel=f"{platform}_gateway",
    )
    return item, message


# --- cancel one of the sender's own requests ------------------------------------------


def _uuid(value: Any) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except ValueError as exc:
        raise ActionError("Mã yêu cầu không hợp lệ.") from exc


async def describe_cancel_target(
    session: AsyncSession, user: User, target: str, target_id: str, today: date
) -> str:
    """Check the target can be cancelled by this sender and describe it; raises ActionError."""
    if target not in CANCEL_TARGETS:
        raise ActionError("Loại yêu cầu không hợp lệ.")
    key = _uuid(target_id)
    if target == "leave_submission":
        item = await session.get(VerificationItem, key)
        if (
            item is None
            or item.source != "chat"
            or item.requester_user_id != user.id
            or item.reason_code == CANCEL_LEAVE_REASON_CODE
        ):
            raise ActionError("Không tìm thấy yêu cầu nghỉ này của bạn.")
        if item.status != "open":
            raise ActionError("Yêu cầu nghỉ này không còn chờ HR nên không rút lại được.")
        p = item.payload
        period = describe_period(
            date.fromisoformat(p["start_date"]),
            date.fromisoformat(p["end_date"]),
            p["start_session"],
            p["end_session"],
        )
        return f"Rút lại yêu cầu nghỉ {period} ({p['days']} ngày) đang chờ HR xác minh"
    if target == "approved_leave":
        row = await session.get(LeaveRequest, key)
        if row is None or user.employee_id is None or row.employee_id != user.employee_id:
            raise ActionError("Không tìm thấy đơn nghỉ này của bạn.")
        if row.status != "approved":
            raise ActionError("Đơn nghỉ này không ở trạng thái đã duyệt.")
        if row.end_date < today:
            raise ActionError("Đơn nghỉ đã qua; hãy liên hệ HR nếu cần điều chỉnh.")
        period = describe_period(row.start_date, row.end_date, row.start_session, row.end_session)
        return (
            f"Gửi HR yêu cầu hủy đơn nghỉ đã duyệt {period} ({row.days} ngày). "
            "Đơn chỉ được hủy và hoàn phép sau khi HR đồng ý"
        )
    if target == "attendance":
        row = await session.get(AttendanceException, key)
        if row is None or user.employee_id is None or row.employee_id != user.employee_id:
            raise ActionError("Không tìm thấy bản báo này của bạn.")
        if row.status == "acknowledged":
            raise ActionError("HR đã xem bản báo này; hãy liên hệ HR nếu cần điều chỉnh.")
        if row.status != "logged":
            raise ActionError("Bản báo này không còn hiệu lực để hủy.")
        from apps.core.app.services.attendance import describe

        return f"Hủy bản báo: {describe(row)}"
    row = await session.get(ChatOutbox, key)
    if row is None or row.user_id != user.id or row.source != "reminder":
        raise ActionError("Không tìm thấy lời nhắc này của bạn.")
    if row.status != "scheduled":
        raise ActionError("Lời nhắc này đã gửi hoặc đã hủy.")
    return f"Hủy lời nhắc lúc {_local(row.deliver_at):%H:%M %d/%m/%Y}"


def _local(moment: datetime) -> datetime:
    from zoneinfo import ZoneInfo

    from apps.core.app.services.chat_outbox import local_zone

    return moment.astimezone(ZoneInfo(local_zone()))


async def _execute_cancel(
    session: AsyncSession, user: User, item: AgentAction, payload: dict[str, Any]
) -> str:
    target, key = payload["target"], _uuid(payload["id"])
    today = datetime.now(UTC).date()
    # Re-check ownership and state: they may have changed since the draft.
    await describe_cancel_target(session, user, target, str(key), today)
    if target == "leave_submission":
        row = await session.scalar(
            select(VerificationItem).where(VerificationItem.id == key).with_for_update()
        )
        assert row is not None
        row.status = "cancelled"
        row.resolved_at = datetime.now(UTC)
        message = "Đã rút lại yêu cầu nghỉ; HR sẽ không xử lý yêu cầu này nữa."
    elif target == "approved_leave":
        row = await session.scalar(
            select(LeaveRequest).where(LeaveRequest.id == key).with_for_update()
        )
        assert row is not None
        employee = await session.get(Employee, row.employee_id)
        open_request = await session.scalar(
            select(VerificationItem.id).where(
                VerificationItem.reason_code == CANCEL_LEAVE_REASON_CODE,
                VerificationItem.source == "chat",
                VerificationItem.status == "open",
                VerificationItem.payload["leave_request_id"].astext == str(row.id),
            )
        )
        if open_request is not None:
            raise ActionError("Bạn đã gửi yêu cầu hủy đơn này; HR đang xem xét.")
        session.add(
            VerificationItem(
                item_type="leave_cancellation",
                source="chat",
                ref_id=None,
                reason_code=CANCEL_LEAVE_REASON_CODE,
                status="open",
                requester_user_id=user.id,
                payload={
                    "employee_id": str(row.employee_id),
                    "employee_code": employee.employee_code if employee else None,
                    "employee_name": employee.full_name if employee else None,
                    "leave_request_id": str(row.id),
                    "start_date": row.start_date.isoformat(),
                    "end_date": row.end_date.isoformat(),
                    "start_session": row.start_session,
                    "end_session": row.end_session,
                    "days": row.days,
                    "platform": item.platform,
                    "platform_user_id": item.platform_user_id,
                },
            )
        )
        message = (
            "Đã gửi HR yêu cầu hủy đơn nghỉ. Đơn vẫn giữ nguyên cho tới khi HR đồng ý; "
            "bạn sẽ được báo kết quả."
        )
    elif target == "attendance":
        row = await session.scalar(
            select(AttendanceException).where(AttendanceException.id == key).with_for_update()
        )
        assert row is not None
        row.status = "cancelled"
        message = "Đã hủy bản báo đi muộn/về sớm/vắng mặt."
    else:
        row = await session.scalar(select(ChatOutbox).where(ChatOutbox.id == key).with_for_update())
        assert row is not None
        row.status = "cancelled"
        message = "Đã hủy lời nhắc."
    await append_audit(
        session,
        actor_user_id=user.id,
        action="own_request_cancelled",
        object_type=target,
        object_id=str(key),
        ip_or_channel=f"{item.platform}_gateway",
    )
    return message


# --- HR replies to a handed-over request ----------------------------------------------


async def describe_handoff_reply(
    session: AsyncSession, user: User, handoff_id: str, reply: str
) -> str:
    handoff = await session.get(HrHandoff, _uuid(handoff_id))
    if handoff is None or not await hr_handoffs.can_manage(session, user, handoff):
        raise ActionError("Không tìm thấy yêu cầu chuyển HR này trong phạm vi của bạn.")
    if handoff.status not in {"open", "in_progress"}:
        raise ActionError("Yêu cầu này không còn mở.")
    clean = " ".join((reply or "").split())
    if len(clean) < 2:
        raise ActionError("Cần nội dung trả lời cho nhân viên.")
    if len(clean) > hr_handoffs.MAX_REPLY_CHARS:
        raise ActionError("Nội dung trả lời quá dài.")
    return f"Trả lời yêu cầu \"{hr_handoffs.read_summary(handoff)[:120]}\": {clean}"


async def _execute_handoff_reply(
    session: AsyncSession, user: User, item: AgentAction, payload: dict[str, Any]
) -> str:
    await describe_handoff_reply(session, user, payload["handoff_id"], payload["reply"])
    handoff = await session.scalar(
        select(HrHandoff).where(HrHandoff.id == _uuid(payload["handoff_id"])).with_for_update()
    )
    assert handoff is not None
    try:
        await hr_handoffs.resolve_handoff(session, user, handoff, payload["reply"], notify=True)
    except hr_handoffs.HandoffError as exc:
        raise ActionError(str(exc)) from exc
    return "Đã gửi câu trả lời; nhân viên sẽ nhận qua chat trong ít phút."


# --- HR announcements -----------------------------------------------------------------


async def announcement_recipients(
    session: AsyncSession, user: User, department_id: str | None, group: str | None = None
) -> list[User]:
    """Linked active employees in the sender's scope; ``group`` narrows by employment type
    or position text (e.g. "thực tập", "part-time")."""
    decision = await authorize(session, user, ANNOUNCE_PERMISSION, channel="agent_tool")
    if not decision.allowed:
        raise ActionError("Bạn không có quyền gửi thông báo qua trợ lý.")
    scope = decision.effective_scope or "none"
    query = (
        select(User)
        .join(Employee, Employee.id == User.employee_id)
        .where(
            User.is_active.is_(True),
            Employee.status == "active",
            (User.telegram_user_id.is_not(None)) | (User.discord_user_id.is_not(None)),
        )
    )
    if department_id:
        dept = _uuid(department_id)
        if scope == "department":
            allowed = await session.scalar(
                select(UserScopeDepartment.department_id).where(
                    UserScopeDepartment.user_id == user.id,
                    UserScopeDepartment.department_id == dept,
                )
            )
            if allowed is None:
                raise ActionError("Phòng ban này nằm ngoài phạm vi của bạn.")
        query = query.where(Employee.department_id == dept)
    elif scope == "department":
        query = query.where(
            Employee.department_id.in_(
                select(UserScopeDepartment.department_id).where(
                    UserScopeDepartment.user_id == user.id
                )
            )
        )
    elif scope != "all":
        raise ActionError("Bạn không có phạm vi gửi thông báo.")
    words = " ".join((group or "").split()).lower()
    if words:
        pattern = f"%{words}%"
        query = query.where(
            or_(
                func.lower(func.coalesce(Employee.labor_relation_type, "")).like(pattern),
                func.lower(func.coalesce(Employee.employment_tier, "")).like(pattern),
                func.lower(func.coalesce(Employee.position, "")).like(pattern),
            )
        )
    recipients = list((await session.scalars(query.limit(MAX_ANNOUNCEMENT_RECIPIENTS + 1))).all())
    if not recipients:
        raise ActionError(
            "Không có nhân viên nào đã liên kết chat trong phạm vi này"
            + (f" thuộc nhóm '{words}'." if words else ".")
        )
    if len(recipients) > MAX_ANNOUNCEMENT_RECIPIENTS:
        raise ActionError("Quá nhiều người nhận; hãy chọn từng phòng ban.")
    return recipients


async def _execute_announcement(
    session: AsyncSession, user: User, item: AgentAction, payload: dict[str, Any]
) -> str:
    from apps.core.app.services.chat_outbox import announcement_text

    recipients = await announcement_recipients(
        session, user, payload.get("department_id"), payload.get("group")
    )
    key = _field_key()
    text = announcement_text(payload["text"])
    now = datetime.now(UTC)
    for recipient in recipients:
        session.add(
            ChatOutbox(
                user_id=recipient.id,
                source="announcement",
                action_id=item.id,
                text_enc=encrypt_field(text, key),
                deliver_at=now,
                status="scheduled",
                attempts=0,
                created_by=user.id,
            )
        )
    return f"Đã xếp lịch gửi thông báo cho {len(recipients)} người; tin sẽ đến trong ít phút."


DOCUMENT_SEND_LIMIT = 20 * 1024 * 1024


async def _execute_document(
    session: AsyncSession, user: User, item: AgentAction, payload: dict[str, Any]
) -> str:
    template = await session.get(DocumentTemplate, _uuid(payload.get("template_id")))
    employee = await session.get(Employee, _uuid(payload.get("employee_id")))
    if template is None or not template.is_active or employee is None:
        raise ActionError("Mẫu giấy tờ hoặc hồ sơ không còn hiệu lực. Hãy nhắn lại.")
    if template.sha256 != payload.get("template_sha256"):
        raise ActionError("Mẫu giấy tờ vừa được HR thay đổi. Hãy nhắn lại để soạn theo mẫu mới.")
    try:
        fields = await hr_documents.check_request(
            session, user, template, employee, dict(payload.get("fields") or {})
        )
        record = await hr_documents.render(
            session, user, template, employee, fields, channel=f"{item.platform}_gateway"
        )
    except hr_documents.DocumentError as exc:
        raise ActionError(str(exc)) from exc
    path = Path(record.preview_pdf_path or record.output_docx_path)
    caption = (
        f"{template.name} – {employee.employee_code}. Bản nháp do trợ lý điền từ mẫu; "
        "HR kiểm tra, ký và đóng dấu trước khi sử dụng."
    )
    sent = False
    if path.is_file() and path.stat().st_size <= DOCUMENT_SEND_LIMIT and item.platform_user_id:
        async with httpx.AsyncClient(timeout=60) as http:
            sent = await direct_messages.send_file(
                http,
                item.platform or "",
                item.platform_user_id,
                path.name,
                path.read_bytes(),
                caption,
            )
    await append_audit(
        session,
        actor_user_id=user.id,
        action="document_sent" if sent else "document_send_failed",
        object_type="generated_document",
        object_id=str(record.id),
        metadata={"platform": item.platform, "file": path.suffix.lstrip(".")},
        ip_or_channel=f"{item.platform}_gateway",
    )
    if sent:
        return f"Đã soạn {template.name} và gửi file cho anh/chị ở tin nhắn này."
    return (
        f"Đã soạn {template.name} và lưu trên máy HR (thư mục HR_AI/documents) nhưng chưa gửi "
        "được file qua chat; anh/chị lấy file trong thư mục đó hoặc nhờ HR gửi giúp."
    )


async def _execute_company_event(
    session: AsyncSession, user: User, item: AgentAction, payload: dict[str, Any]
) -> str:
    try:
        event, count = await company_events.publish(
            session, user, payload, channel=f"{item.platform}_gateway"
        )
    except company_events.EventError as exc:
        raise ActionError(str(exc)) from exc
    when = company_events.describe_dates(event.start_date, event.end_date)
    sent = f" và xếp lịch gửi cho {count} người" if count else ""
    off = " Những ngày này không tính là ngày công." if event.is_day_off else ""
    return f"Đã lưu \"{event.title}\" ({when}){sent}.{off}"


DESKTOP_PERMISSIONS = {
    "xlsx_edit": ("desktop.office.process", "desktop.files.write"),
    "pdf_transform": ("desktop.office.process", "desktop.files.write"),
    "print_file": ("documents.print",),
}


async def _desktop_allowed(session: AsyncSession, user: User, kind: str) -> None:
    for code in DESKTOP_PERMISSIONS[kind]:
        decision = await authorize(session, user, code, channel="agent_action")
        if not decision.allowed:
            raise ActionError("Bạn không còn quyền thực hiện thao tác này.")


async def _execute_desktop(
    session: AsyncSession, user: User, item: AgentAction, payload: dict[str, Any]
) -> str:
    """Run a confirmed Desktop Agent operation with exactly the stored payload."""
    await _desktop_allowed(session, user, item.kind)
    endpoint = {
        "xlsx_edit": "/office/xlsx/edit",
        "pdf_transform": "/office/pdf/transform",
        "print_file": "/print/send",
    }[item.kind]
    try:
        result = await desktop_client.desktop_call(endpoint, payload, timeout=120)
    except desktop_client.DesktopError as exc:
        await append_audit(
            session,
            actor_user_id=user.id,
            action=f"desktop_{item.kind}_failed",
            object_type="agent_action",
            object_id=str(item.id),
            metadata={"reason": str(exc)[:200]},
            ip_or_channel=f"{item.platform}_gateway",
        )
        raise ActionError(f"Chưa thực hiện được: {exc}") from exc
    await append_audit(
        session,
        actor_user_id=user.id,
        action=f"desktop_{item.kind}_done",
        object_type="agent_action",
        object_id=str(item.id),
        metadata={
            key: payload.get(key)
            for key in ("output_name", "operation", "printer_name", "copies")
            if payload.get(key) is not None
        },
        ip_or_channel=f"{item.platform}_gateway",
    )
    if item.kind == "print_file":
        return (
            f"Đã gửi lệnh in {payload.get('copies', 1)} bản tới máy in "
            f"{payload.get('printer_name')}. Hệ thống không xác nhận được giấy đã in xong; "
            "anh/chị kiểm tra tại máy in."
        )
    output = result.get("path") or result.get("output_path") or payload.get("output_name")
    name = PureWindowsPath(str(output)).name if output else payload.get("output_name")
    return f"Đã tạo file mới {name} trong thư mục workspace trên máy HR. File gốc giữ nguyên."


EXECUTORS = {
    "cancel_request": _execute_cancel,
    "handoff_reply": _execute_handoff_reply,
    "announcement": _execute_announcement,
    "document": _execute_document,
    "company_event": _execute_company_event,
    "xlsx_edit": _execute_desktop,
    "pdf_transform": _execute_desktop,
    "print_file": _execute_desktop,
}


async def cancel_pending(session: AsyncSession, item: AgentAction) -> None:
    item.status = "cancelled"
    item.code_hash = None

