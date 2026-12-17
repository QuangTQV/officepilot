"""Minimal Gmail API client shared by the watcher (read) and replies sent by HR.

Sending needs the OAuth token to include the ``gmail.send`` scope. Callers decide
whether sending is allowed; this module only talks to Google.
"""

from __future__ import annotations

import base64
import json
import os
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import make_msgid, parseaddr
from pathlib import Path

import httpx

GMAIL_API = "https://gmail.googleapis.com/gmail/v1/users"


class GmailNotConfigured(RuntimeError):
    """OAuth client/token files are missing."""


def mailbox() -> str:
    return os.getenv("GMAIL_MAILBOX", "").strip() or "me"


async def access_token(http: httpx.AsyncClient) -> str:
    token_path = Path(os.getenv("GOOGLE_OAUTH_TOKEN_FILE", ""))
    client_path = Path(os.getenv("GOOGLE_OAUTH_CLIENT_FILE", ""))
    if not token_path.is_file() or not client_path.is_file():
        raise GmailNotConfigured("Google OAuth client/token file is not configured")
    token_data = json.loads(token_path.read_text(encoding="utf-8"))
    if (
        token_data.get("access_token")
        and float(token_data.get("expiry_timestamp", 0)) > datetime.now(UTC).timestamp() + 60
    ):
        return str(token_data["access_token"])
    client_data = json.loads(client_path.read_text(encoding="utf-8"))
    client = client_data.get("installed") or client_data.get("web") or client_data
    response = await http.post(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": client["client_id"],
            "client_secret": client["client_secret"],
            "refresh_token": token_data["refresh_token"],
            "grant_type": "refresh_token",
        },
    )
    response.raise_for_status()
    return str(response.json()["access_token"])


def address_only(value: str) -> str | None:
    """The bare address from a From header, or None when it is not a usable address."""
    _name, address = parseaddr(value or "")
    address = address.strip()
    if (
        not address
        or address.count("@") != 1
        or any(ch in address for ch in "\r\n ,;<>")
        or len(address) > 254
    ):
        return None
    local, domain = address.split("@")
    return address if local and "." in domain else None


def reply_subject(original: str) -> str:
    subject = " ".join((original or "").split())[:900]
    return subject if subject.casefold().startswith("re:") else f"Re: {subject}"


def build_raw_message(
    *, to: str, subject: str, body: str, sender: str | None, in_reply_to: str | None
) -> str:
    message = EmailMessage()
    message["To"] = to
    if sender:
        message["From"] = sender
    message["Subject"] = " ".join(subject.split())
    message["Message-ID"] = make_msgid(domain="officepilot.local")
    if in_reply_to:
        message["In-Reply-To"] = in_reply_to
        message["References"] = in_reply_to
    message.set_content(body)
    return base64.urlsafe_b64encode(message.as_bytes()).decode("ascii")


async def original_message_id(http: httpx.AsyncClient, token: str, gmail_id: str) -> str | None:
    """The RFC 822 Message-ID of a received email, used to thread the reply."""
    response = await http.get(
        f"{GMAIL_API}/{mailbox()}/messages/{gmail_id}",
        params={"format": "metadata", "metadataHeaders": "Message-ID"},
        headers={"Authorization": f"Bearer {token}"},
    )
    response.raise_for_status()
    for header in response.json().get("payload", {}).get("headers", []):
        if str(header.get("name", "")).casefold() == "message-id":
            value = str(header.get("value", "")).strip()
            return value if value.startswith("<") and value.endswith(">") else None
    return None


async def send_message(
    http: httpx.AsyncClient, token: str, *, raw: str, thread_id: str | None
) -> str:
    body: dict[str, str] = {"raw": raw}
    if thread_id:
        body["threadId"] = thread_id
    response = await http.post(
        f"{GMAIL_API}/{mailbox()}/messages/send",
        json=body,
        headers={"Authorization": f"Bearer {token}"},
    )
    response.raise_for_status()
    return str(response.json().get("id", ""))


class DesktopGmailError(RuntimeError):
    """The Desktop Agent could not complete a Gmail step in Chrome."""

    def __init__(self, code: str, status_code: int | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code


async def desktop_gmail(path: str, payload: dict, *, timeout: float = 180) -> dict:
    """Run one fixed Gmail procedure (``/gmail/fetch`` or ``/gmail/reply``) in Chrome."""
    from apps.core.app.config import get_settings

    settings = get_settings()
    token = settings.desktop_agent_token.get_secret_value()
    if not token:
        raise DesktopGmailError("desktop_agent_not_configured")
    try:
        async with httpx.AsyncClient(timeout=timeout) as http:
            response = await http.post(
                f"{settings.desktop_agent_url.rstrip('/')}{path}",
                headers={"X-Internal-Token": token},
                json=payload,
            )
    except httpx.TimeoutException as exc:
        raise DesktopGmailError("unknown_outcome_timeout") from exc
    except httpx.HTTPError as exc:
        raise DesktopGmailError("desktop_agent_unavailable") from exc
    if response.status_code >= 400:
        raise DesktopGmailError(f"desktop_http_{response.status_code}", response.status_code)
    data = response.json()
    if not isinstance(data, dict):
        raise DesktopGmailError("desktop_bad_response")
    return data
