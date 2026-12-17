"""Chrome mode for Gmail: configuration and the watcher path (no database needed)."""

import types

import pytest
from pydantic import ValidationError

from apps.core.app.api.tool_config import GmailWatcherConfigUpdate
from apps.core.app.services import gmail_client, tool_configuration
from apps.workers import gmail_watcher


class _Session:
    def __init__(self, stored: set[str], setting=None) -> None:
        self.stored = stored
        self.setting = setting
        self.committed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return None

    async def scalar(self, statement):
        wanted = statement.compile().params.get("gmail_message_id_1")
        return 1 if wanted in self.stored else None

    async def get(self, _model, _key):
        return self.setting

    async def commit(self):
        self.committed = True


@pytest.mark.asyncio
async def test_env_defaults_keep_api_mode_and_sending_off(monkeypatch):
    for name in ("GMAIL_BACKEND", "GMAIL_BROWSER_ACCOUNT", "GMAIL_SEND_ENABLED"):
        monkeypatch.delenv(name, raising=False)
    config = await tool_configuration.get_gmail_watcher_config(_Session(set()))
    assert config["backend"] == "api"
    assert config["send_enabled"] is False
    assert config["browser_account"] == ""


@pytest.mark.asyncio
async def test_saved_settings_choose_chrome_and_unknown_backends_fall_back(monkeypatch):
    monkeypatch.delenv("GMAIL_SEND_ENABLED", raising=False)
    row = types.SimpleNamespace(
        value={
            "query": "is:unread",
            "mailbox": "me",
            "poll_seconds": 60,
            "backend": "browser",
            "browser_account": "hr@example.test",
            "send_enabled": True,
        }
    )
    config = await tool_configuration.get_gmail_watcher_config(_Session(set(), row))
    assert (config["backend"], config["browser_account"], config["send_enabled"]) == (
        "browser",
        "hr@example.test",
        True,
    )
    row.value = {**row.value, "backend": "imap"}
    assert (await tool_configuration.get_gmail_watcher_config(_Session(set(), row)))[
        "backend"
    ] == "api"
    # Settings saved before this option existed keep sending off.
    row.value = {"query": "is:unread", "mailbox": "me", "poll_seconds": 60}
    assert (await tool_configuration.get_gmail_watcher_config(_Session(set(), row)))[
        "send_enabled"
    ] is False


def test_config_update_validates_backend_and_account():
    base = {"query": "is:unread", "mailbox": "me", "poll_seconds": 60}
    assert GmailWatcherConfigUpdate(**base).backend == "api"
    assert GmailWatcherConfigUpdate(**base, backend="browser", browser_account="").backend
    for bad in ({"backend": "shell"}, {"browser_account": "a@x.test, b@y.test"}):
        with pytest.raises(ValidationError):
            GmailWatcherConfigUpdate(**base, **bad)


@pytest.mark.asyncio
async def test_watcher_reads_through_chrome_and_never_offers_auth_headers(monkeypatch):
    calls = []

    async def fake_desktop(path, payload, **_kwargs):
        calls.append((path, payload))
        return {
            "messages": [
                {
                    "message_id": "msg0001aa",
                    "thread_id": "thread0001",
                    "subject": "Xin nghỉ",
                    "from_address": "A <a@example.test>",
                    "body": "Xin nghỉ 21/12/2026",
                },
                {"message_id": "already01", "thread_id": "t2", "from_address": "B <b@x.test>"},
                {"message_id": "../bad", "thread_id": "t3", "from_address": "C <c@x.test>"},
                "not-a-dict",
            ]
        }

    stored = []

    async def fake_store(_session, _key, **fields):
        stored.append(fields)

    session = _Session({"already01"})
    monkeypatch.setattr(gmail_client, "desktop_gmail", fake_desktop)
    monkeypatch.setattr(gmail_watcher, "_store_message", fake_store)
    monkeypatch.setattr(gmail_watcher, "SessionLocal", lambda: session)
    count = await gmail_watcher.poll_browser_once(
        "key", {"query": "label:HR-AI is:unread", "browser_account": "hr@example.test"}
    )
    assert count == 1 and session.committed
    assert calls == [
        (
            "/gmail/fetch",
            {"query": "label:HR-AI is:unread", "max_messages": 20, "account": "hr@example.test"},
        )
    ]
    assert stored[0]["gmail_id"] == "msg0001aa"
    assert stored[0]["thread_id"] == "thread0001"
    # No Authentication-Results from a web page, so automatic approval can never pass.
    assert stored[0]["header_map"] == {}
