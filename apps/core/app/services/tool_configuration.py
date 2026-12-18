from __future__ import annotations

import os
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.models.operations import SystemSetting

LEAVE_AUTO_APPROVAL_KEY = "gmail_leave_auto_approval"
MAX_LEAVE_AUTO_APPROVAL_DAYS = 366
GMAIL_WATCHER_CONFIG_KEY = "gmail_watcher_config"
LEAVE_CALENDAR_KEY = "leave_calendar_config"
LEAVE_CHAT_KEY = "leave_chat_config"
LEAVE_CHAT_MODES = ("email_guide", "submit")
EMAIL_PATTERN = r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$"
WEEKDAY_CODES = {"MON": 0, "TUE": 1, "WED": 2, "THU": 3, "FRI": 4, "SAT": 5, "SUN": 6}


def _parse_config(value: Any, source: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {"enabled": False, "max_days": 0, "source": source}
    enabled = value.get("enabled") is True
    raw_days = value.get("max_days", 0)
    if isinstance(raw_days, bool) or not isinstance(raw_days, int):
        return {"enabled": False, "max_days": 0, "source": source}
    if not 0 <= raw_days <= MAX_LEAVE_AUTO_APPROVAL_DAYS or (enabled and raw_days < 1):
        return {"enabled": False, "max_days": 0, "source": source}
    return {"enabled": enabled, "max_days": raw_days, "source": source}


async def get_leave_auto_approval_config(session: AsyncSession) -> dict[str, Any]:
    row = await session.get(SystemSetting, LEAVE_AUTO_APPROVAL_KEY)
    if row is not None:
        return _parse_config(row.value, "database")
    env_enabled = os.getenv("GMAIL_LEAVE_AUTO_APPROVE_ENABLED", "false").casefold() == "true"
    try:
        env_days = int(os.getenv("GMAIL_LEAVE_AUTO_APPROVE_MAX_DAYS", "0"))
    except ValueError:
        env_days = 0
    source = "environment" if env_enabled or env_days else "default"
    return _parse_config({"enabled": env_enabled, "max_days": env_days}, source)


GMAIL_BACKENDS = ("api", "browser")


def _env_flag(name: str) -> bool:
    return os.getenv(name, "false").strip().casefold() in {"1", "true", "yes", "on"}


def _gmail_extras(value: dict[str, Any]) -> dict[str, Any]:
    backend = str(value.get("backend", "api"))
    account = str(value.get("browser_account") or "").strip()
    return {
        "backend": backend if backend in GMAIL_BACKENDS else "api",
        "browser_account": account,
        "send_enabled": bool(value.get("send_enabled", False)),
    }


async def get_gmail_watcher_config(session: AsyncSession) -> dict[str, Any]:
    row = await session.get(SystemSetting, GMAIL_WATCHER_CONFIG_KEY)
    if row is not None and isinstance(row.value, dict):
        value = row.value
        raw_interval = value.get("poll_seconds", 120)
        try:
            interval = int(raw_interval)
        except (TypeError, ValueError):
            interval = 120
        extras = _gmail_extras(
            {
                "backend": value.get("backend", os.getenv("GMAIL_BACKEND", "api")),
                "browser_account": value.get(
                    "browser_account", os.getenv("GMAIL_BROWSER_ACCOUNT", "")
                ),
                "send_enabled": value.get("send_enabled", _env_flag("GMAIL_SEND_ENABLED")),
            }
        )
        return {
            "query": str(value.get("query", "label:HR-AI is:unread")),
            "mailbox": str(value.get("mailbox", "me")),
            "poll_seconds": max(30, min(3600, interval)),
            **extras,
            "source": "database",
        }
    try:
        interval = int(os.getenv("GMAIL_POLL_SECONDS", "120"))
    except ValueError:
        interval = 120
    return {
        "query": os.getenv("GMAIL_QUERY", "label:HR-AI is:unread"),
        "mailbox": os.getenv("GMAIL_MAILBOX", "me") or "me",
        "poll_seconds": max(30, min(3600, interval)),
        **_gmail_extras(
            {
                "backend": os.getenv("GMAIL_BACKEND", "api"),
                "browser_account": os.getenv("GMAIL_BROWSER_ACCOUNT", ""),
                "send_enabled": _env_flag("GMAIL_SEND_ENABLED"),
            }
        ),
        "source": "environment",
    }


def _leave_chat(value: dict[str, Any], source: str) -> dict[str, Any]:
    import re

    mode = str(value.get("mode") or "email_guide")
    email_to = str(value.get("email_to") or "").strip()
    if email_to and not re.fullmatch(EMAIL_PATTERN, email_to):
        email_to = ""
    return {
        "mode": mode if mode in LEAVE_CHAT_MODES else "email_guide",
        "email_to": email_to,
        "extra_note": " ".join(str(value.get("extra_note") or "").split())[:300],
        "source": source,
    }


async def get_leave_chat_config(session: AsyncSession) -> dict[str, Any]:
    """How a leave request made in chat is handled.

    "email_guide" (default): the bot drafts the email and the employee sends it to HR
    themselves, as the company process asks. "submit": the bot files the request into the
    HR verification queue after the sender confirms a code.
    """
    row = await session.get(SystemSetting, LEAVE_CHAT_KEY)
    if row is not None and isinstance(row.value, dict):
        return _leave_chat(row.value, "database")
    mailbox = os.getenv("GMAIL_MAILBOX", "")
    return _leave_chat(
        {
            "mode": os.getenv("LEAVE_CHAT_MODE", "email_guide"),
            "email_to": os.getenv("LEAVE_EMAIL_TO", "") or (mailbox if "@" in mailbox else ""),
            "extra_note": os.getenv("LEAVE_EMAIL_NOTE", ""),
        },
        "environment",
    )


async def get_leave_calendar_config(
    session: AsyncSession, *, include_events: bool = True
) -> dict[str, Any]:
    """Working days and holidays; company day-off events count as holidays unless excluded."""
    config = await _stored_leave_calendar(session)
    if include_events:
        from apps.core.app.services.company_events import day_off_dates

        extra = await day_off_dates(session)
        if extra:
            config = {**config, "holidays": sorted(set(config["holidays"]) | set(extra))}
    return config


async def _stored_leave_calendar(session: AsyncSession) -> dict[str, Any]:
    from datetime import date

    row = await session.get(SystemSetting, LEAVE_CALENDAR_KEY)
    if row and isinstance(row.value, dict):
        value = row.value
        days = value.get("working_days", [0, 1, 2, 3, 4])
        dates = value.get("holidays", [])
        if not isinstance(days, list):
            days = []
        if not isinstance(dates, list):
            dates = []
        return {
            "working_days": sorted(
                {d for d in days if isinstance(d, int) and not isinstance(d, bool) and 0 <= d <= 6}
            ),
            "holidays": sorted(
                {
                    date.fromisoformat(d).isoformat()
                    for d in dates
                    if isinstance(d, str) and _valid_date(d)
                }
            ),
            "source": "database",
        }
    configured = os.getenv("WORKING_DAYS", "MON-FRI").strip().upper()
    if configured == "MON-FRI":
        days = [0, 1, 2, 3, 4]
    else:
        days = sorted(
            {WEEKDAY_CODES[p.strip()] for p in configured.split(",") if p.strip() in WEEKDAY_CODES}
        ) or [0, 1, 2, 3, 4]
    holidays = []
    for value in os.getenv("HR_HOLIDAYS", "").split(","):
        if _valid_date(value.strip()):
            holidays.append(value.strip())
    return {"working_days": days, "holidays": sorted(set(holidays)), "source": "environment"}


def _valid_date(value: str) -> bool:
    from datetime import date

    try:
        date.fromisoformat(value)
        return True
    except ValueError:
        return False


VISION_POLICY_KEY = "llm_vision_policy"


async def get_vision_policy(session: AsyncSession) -> dict[str, Any]:
    """Whether images may be sent to a cloud (API) model; off unless a Superadmin allows it."""
    row = await session.get(SystemSetting, VISION_POLICY_KEY)
    if row is not None and isinstance(row.value, dict):
        return {
            "images_allow_cloud": bool(row.value.get("images_allow_cloud")),
            "source": "database",
        }
    return {"images_allow_cloud": _env_flag("LLM_IMAGES_ALLOW_CLOUD"), "source": "environment"}
