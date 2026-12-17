"""Send a private message to a user on whichever chat platform they linked.

Telegram is tried first, then Discord, so an employee who only uses Discord still
hears about their leave request. Callers treat ``None`` (no linked platform with a
configured bot) as "needs manual delivery" and ``False`` as a failed attempt; a
message is never reported as sent unless a platform accepted it.
"""

from __future__ import annotations

import json
import os
from typing import Literal

import httpx

from apps.core.app.config import get_settings
from apps.core.app.models.hr import User

Bot = Literal["employee", "executive"]
BOT_ENV = {
    ("telegram", "employee"): "TELEGRAM_EMP_BOT_TOKEN",
    ("telegram", "executive"): "TELEGRAM_EXEC_BOT_TOKEN",
    ("discord", "employee"): "DISCORD_EMP_BOT_TOKEN",
    ("discord", "executive"): "DISCORD_EXEC_BOT_TOKEN",
}


def _env_or_setting(name: str) -> str | None:
    value = os.environ.get(name)
    if value is None:
        secret = getattr(get_settings(), name.casefold(), None)
        if secret is None:
            return None
        value = secret.get_secret_value() if hasattr(secret, "get_secret_value") else str(secret)
    return value


def bot_token(platform: str, bot: Bot) -> str:
    if platform == "discord":
        # One Discord application may serve both roles (DISCORD_BOT_TOKEN), as the gateway allows.
        unified = (_env_or_setting("DISCORD_BOT_TOKEN") or "").strip()
        if unified:
            return unified
    name = BOT_ENV[(platform, bot)]
    # Workers export the variables; Core reads them from .env through its settings.
    # A variable set to "" means "turned off" and is not overridden by .env.
    value = os.environ.get(name)
    if value is None:
        secret = getattr(get_settings(), name.casefold(), None)
        value = secret.get_secret_value() if secret is not None else ""
    return value.strip()


def any_bot_configured(bot: Bot) -> bool:
    return any(bot_token(platform, bot) for platform in ("telegram", "discord"))


def routes(user: User, bot: Bot) -> list[tuple[str, int, str]]:
    """(platform, platform user id, token) for each linked platform whose bot is configured."""
    found = []
    for platform, platform_id in (
        ("telegram", user.telegram_user_id),
        ("discord", user.discord_user_id),
    ):
        token = bot_token(platform, bot)
        if platform_id is not None and token:
            found.append((platform, int(platform_id), token))
    return found


async def send_telegram(http: httpx.AsyncClient, token: str, chat_id: int, text: str) -> bool:
    response = await http.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        json={"chat_id": chat_id, "text": text[:4000]},
    )
    return response.is_success and response.json().get("ok") is True


async def send_discord(http: httpx.AsyncClient, token: str, user_id: int, text: str) -> bool:
    headers = {"Authorization": f"Bot {token}"}
    channel = await http.post(
        "https://discord.com/api/v10/users/@me/channels",
        headers=headers,
        json={"recipient_id": str(user_id)},
    )
    if not channel.is_success:
        return False
    response = await http.post(
        f"https://discord.com/api/v10/channels/{channel.json()['id']}/messages",
        headers=headers,
        json={"content": text[:1900]},
    )
    return response.is_success


async def send_to_user(
    http: httpx.AsyncClient, user: User, text: str, *, bot: Bot = "employee"
) -> bool | None:
    """True when a platform accepted the message, False when all failed, None when unreachable."""
    available = routes(user, bot)
    if not available:
        return None
    for platform, platform_id, token in available:
        send = send_telegram if platform == "telegram" else send_discord
        try:
            if await send(http, token, platform_id, text):
                return True
        except (httpx.HTTPError, ValueError, KeyError):
            continue
    return False


async def send_file(
    http: httpx.AsyncClient,
    platform: str,
    platform_user_id: int,
    file_name: str,
    data: bytes,
    caption: str,
) -> bool:
    """Send a file to the chat the request came from; True only if a bot accepted it."""
    tokens = []
    for bot in ("employee", "executive"):
        token = bot_token(platform, bot)  # type: ignore[arg-type]
        if token and token not in tokens:
            tokens.append(token)
    for token in tokens:
        try:
            if platform == "telegram":
                response = await http.post(
                    f"https://api.telegram.org/bot{token}/sendDocument",
                    data={"chat_id": str(platform_user_id), "caption": caption[:1000]},
                    files={"document": (file_name, data)},
                )
                if response.is_success and response.json().get("ok") is True:
                    return True
                continue
            headers = {"Authorization": f"Bot {token}"}
            channel = await http.post(
                "https://discord.com/api/v10/users/@me/channels",
                headers=headers,
                json={"recipient_id": str(platform_user_id)},
            )
            if not channel.is_success:
                continue
            response = await http.post(
                f"https://discord.com/api/v10/channels/{channel.json()['id']}/messages",
                headers=headers,
                data={"payload_json": json.dumps({"content": caption[:1900]})},
                files={"files[0]": (file_name, data)},
            )
            if response.is_success:
                return True
        except (httpx.HTTPError, ValueError, KeyError):
            continue
    return False
