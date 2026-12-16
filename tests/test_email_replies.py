import base64
import email
import json
import os
import uuid
from email import policy

import httpx
import pytest
from cryptography.fernet import Fernet

from apps.core.app.api import email_replies
from apps.core.app.config import get_settings
from apps.core.app.rbac.seed import ROLE_PERMISSION_DEFAULTS
from apps.core.app.services import gmail_client


@pytest.fixture(autouse=True)
def secrets(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("APP_SECRET_KEY", "k" * 48)
    monkeypatch.setenv("FIELD_ENCRYPTION_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_recipient_is_a_single_clean_address():
    assert gmail_client.address_only("Nguyễn Văn A <a.nguyen@example.test>") == (
        "a.nguyen@example.test"
    )
    for bad in ("", "no-address", "a@b", "x@example.test, y@example.test", "a@@example.test"):
        assert gmail_client.address_only(bad) is None


def test_reply_subject_and_raw_message():
    assert gmail_client.reply_subject("Xin nghỉ phép") == "Re: Xin nghỉ phép"
    assert gmail_client.reply_subject("RE: Xin nghỉ") == "RE: Xin nghỉ"
    raw = gmail_client.build_raw_message(
        to="a@example.test",
        subject="Re: Xin nghỉ\r\nBcc: evil@example.test",
        body="Chào anh/chị,\nHR cần thêm mã nhân viên.",
        sender=None,
        in_reply_to="<orig@mail.example.test>",
    )
    parsed = email.message_from_bytes(base64.urlsafe_b64decode(raw), policy=policy.default)
    assert parsed["To"] == "a@example.test"
    assert parsed["Bcc"] is None  # a newline in the subject cannot add headers
    assert parsed["In-Reply-To"] == parsed["References"] == "<orig@mail.example.test>"
    assert "mã nhân viên" in parsed.get_content()


def test_draft_asks_for_what_hr_needs():
    assert "Mã nhân viên" in email_replies.draft_body("leave_email_requires_hr_review", "Xin nghỉ")
    assert "cần hủy" in email_replies.draft_body("LEAVE_CANCELLATION_REQUIRES_HR", "Hủy nghỉ")
    assert "khoảng ngày mới" in email_replies.draft_body("LEAVE_CHANGE_REQUIRES_HR", "Đổi")


def test_only_hr_and_superadmin_may_send_email_by_default():
    granted = {
        role
        for role, grants in ROLE_PERMISSION_DEFAULTS.items()
        if ("email.send", "none") in grants
    }
    assert granted == {"superadmin", "hr"}


DATABASE_URL = os.getenv("OFFICEPILOT_TEST_DATABASE_URL")


@pytest.mark.skipif(not DATABASE_URL, reason="needs a migrated throwaway PostgreSQL database")
async def test_reply_is_previewed_confirmed_once_and_sent_in_thread(monkeypatch):
    from datetime import UTC, datetime

    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from apps.core.app.api import dependencies
    from apps.core.app.db import get_db
    from apps.core.app.main import app
    from apps.core.app.models.audit import AuditLog
    from apps.core.app.models.email import EmailMessage, OutgoingEmail, VerificationItem
    from apps.core.app.models.hr import Role, User
    from apps.core.app.rbac.seed import seed_rbac
    from apps.core.app.security.crypto import encrypt_field

    sent: list[dict] = []
    gmail_status = {"send": 200}

    def gmail(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(
                200,
                json={"payload": {"headers": [{"name": "Message-ID", "value": "<o@x.test>"}]}},
            )
        sent.append(json.loads(request.content))
        return httpx.Response(gmail_status["send"], json={"id": "gmail-123"})

    real_client = httpx.AsyncClient

    def client_factory(*args, **kwargs):
        kwargs.setdefault("transport", httpx.MockTransport(gmail))
        return real_client(*args, **kwargs)

    async def fake_token(_http):
        return "token"

    monkeypatch.setattr(email_replies.httpx, "AsyncClient", client_factory)
    monkeypatch.setattr(gmail_client, "access_token", fake_token)
    gmail_config = {"send_enabled": False, "backend": "api", "browser_account": ""}

    async def fake_config(_session):
        return dict(gmail_config)

    monkeypatch.setattr(email_replies, "_gmail_config", fake_config)
    chrome_calls: list[tuple[str, dict]] = []
    chrome_status = {"code": None}

    async def fake_desktop(path, payload, **_kwargs):
        chrome_calls.append((path, payload))
        if chrome_status["code"]:
            raise gmail_client.DesktopGmailError("x", chrome_status["code"])
        return {"ok": True}

    monkeypatch.setattr(gmail_client, "desktop_gmail", fake_desktop)

    engine = create_async_engine(DATABASE_URL)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    tag = uuid.uuid4().hex[:6]
    key = get_settings().field_encryption_key.get_secret_value()
    async with factory() as session:
        await seed_rbac(session)
        roles = {r.code: r for r in (await session.scalars(select(Role))).all()}
        hr = User(role_id=roles["hr"].id, dashboard_username=f"hr-{tag}")
        staff = User(role_id=roles["employee"].id, dashboard_username=f"nv-{tag}")
        message = EmailMessage(
            gmail_message_id=f"g-{tag}",
            thread_id=f"t-{tag}",
            from_address="Nguyễn Văn A <a.nguyen@example.test>",
            subject="Xin nghỉ phép",
            received_at=datetime.now(UTC),
            body_text=encrypt_field("Cho em nghỉ tuần sau", key),
            classification="leave_request",
            process_status="needs_verification",
            parse_result={},
        )
        session.add_all([hr, staff, message])
        await session.flush()
        item = VerificationItem(
            item_type="leave_email",
            ref_id=message.id,
            reason_code="leave_email_requires_hr_review",
            payload={},
            status="open",
        )
        session.add(item)
        await session.commit()

    current = {"user": hr.id}

    async def override_db():
        async with factory() as s:
            yield s

    async def override_user():
        async with factory() as s:
            return await s.get(User, current["user"])

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[dependencies.get_current_user] = override_user
    client = real_client(transport=httpx.ASGITransport(app=app), base_url="http://t")
    body = {"verification_item_id": str(item.id), "body": "Chào anh, HR cần mã nhân viên."}
    try:
        assert (await client.post("/api/v1/email-replies/prepare", json=body)).status_code == 409

        gmail_config["send_enabled"] = True
        current["user"] = staff.id
        assert (await client.post("/api/v1/email-replies/prepare", json=body)).status_code == 403

        current["user"] = hr.id
        draft = await client.get(
            "/api/v1/email-replies/draft", params={"verification_item_id": str(item.id)}
        )
        assert draft.json()["to_address"] == "a.nguyen@example.test"
        prepared = (await client.post("/api/v1/email-replies/prepare", json=body)).json()
        assert prepared["to_address"] == "a.nguyen@example.test"
        assert prepared["subject"] == "Re: Xin nghỉ phép"
        assert sent == []  # nothing goes out before confirmation

        wrong = await client.post(
            f"/api/v1/email-replies/{prepared['id']}/send", json={"confirmation_hash": "0" * 64}
        )
        assert wrong.status_code == 409
        ok = await client.post(
            f"/api/v1/email-replies/{prepared['id']}/send",
            json={"confirmation_hash": prepared["confirmation_hash"]},
        )
        assert ok.status_code == 200, ok.text
        assert ok.json()["status"] == "sent"
        again = await client.post(
            f"/api/v1/email-replies/{prepared['id']}/send",
            json={"confirmation_hash": prepared["confirmation_hash"]},
        )
        assert again.status_code == 409
        assert len(sent) == 1 and sent[0]["threadId"] == f"t-{tag}"
        parsed = email.message_from_bytes(
            base64.urlsafe_b64decode(sent[0]["raw"]), policy=policy.default
        )
        assert parsed["To"] == "a.nguyen@example.test"
        assert parsed["In-Reply-To"] == "<o@x.test>"

        # A Gmail refusal is recorded and reported, never shown as sent.
        gmail_status["send"] = 403
        prepared = (await client.post("/api/v1/email-replies/prepare", json=body)).json()
        refused = await client.post(
            f"/api/v1/email-replies/{prepared['id']}/send",
            json={"confirmation_hash": prepared["confirmation_hash"]},
        )
        assert refused.status_code == 502 and "gmail.send" in refused.json()["detail"]

        # Chrome mode: the Desktop Agent replies in the thread to the original sender only.
        gmail_config.update(backend="browser", browser_account="hr@example.test")
        prepared = (await client.post("/api/v1/email-replies/prepare", json=body)).json()
        assert chrome_calls == []
        via_chrome = await client.post(
            f"/api/v1/email-replies/{prepared['id']}/send",
            json={"confirmation_hash": prepared["confirmation_hash"]},
        )
        assert via_chrome.status_code == 200 and via_chrome.json()["status"] == "sent"
        assert chrome_calls[-1] == (
            "/gmail/reply",
            {
                "thread_id": f"t-{tag}",
                "expected_recipient": "a.nguyen@example.test",
                "body": "Chào anh, HR cần mã nhân viên.",
                "account": "hr@example.test",
            },
        )
        assert len(sent) == 2  # the API was not used in Chrome mode (1 sent + 1 refused)

        chrome_status["code"] = 409
        prepared = (await client.post("/api/v1/email-replies/prepare", json=body)).json()
        mismatch = await client.post(
            f"/api/v1/email-replies/{prepared['id']}/send",
            json={"confirmation_hash": prepared["confirmation_hash"]},
        )
        assert mismatch.status_code == 502 and "không khớp" in mismatch.json()["detail"]
    finally:
        await client.aclose()
        app.dependency_overrides.clear()

    async with factory() as session:
        rows = (
            await session.scalars(
                select(OutgoingEmail).where(OutgoingEmail.source_email_id == message.id)
            )
        ).all()
        assert sorted(r.status for r in rows) == ["failed", "failed", "sent", "sent"]
        assert {r.error for r in rows} == {None, "gmail_http_403", "browser_recipient_mismatch"}
        assert all("mã nhân viên" not in r.body_enc for r in rows)
        logs = (
            await session.scalars(select(AuditLog).where(AuditLog.object_type == "outgoing_email"))
        ).all()
        actions = {log.action for log in logs}
        assert {"email_reply_prepared", "email_reply_sent", "email_reply_failed"} <= actions
        assert "mã nhân viên" not in json.dumps([log.metadata_json for log in logs])
    await engine.dispose()
