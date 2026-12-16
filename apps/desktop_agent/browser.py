"""Read-only Chrome CDP access with a deny-by-default domain allowlist."""

from __future__ import annotations

import os
import re
import secrets
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

import yaml
from fastapi import Header, HTTPException
from pydantic import BaseModel, Field, model_validator

from apps.desktop_agent.browser_policy import AllowedService, authorize_url
from apps.desktop_agent.config import resolve_config_file
from apps.desktop_agent.service import _auth, app


class BrowserReadRequest(BaseModel):
    url: str = Field(min_length=9, max_length=2048)
    max_chars: int = Field(default=12000, ge=1, le=12000)


def _allowed_services() -> list[AllowedService]:
    config_path = resolve_config_file()
    try:
        config = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        config = {}
    configured_domains = config.get("browser_allowed_domains") if isinstance(config, dict) else None
    domains = (
        configured_domains
        if isinstance(configured_domains, list)
        else [
            item.strip().casefold()
            for item in os.getenv("BROWSER_ALLOWED_DOMAINS", "").split(",")
            if item.strip()
        ]
    )
    configured_actions = config.get("browser_allowed_actions") if isinstance(config, dict) else None
    actions = configured_actions if isinstance(configured_actions, list) else ["read"]
    return [
        AllowedService(domain=str(domain).casefold(), actions=frozenset(actions))
        for domain in domains
    ]


def _allowed_actions() -> set[str]:
    try:
        config = yaml.safe_load(resolve_config_file().read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        config = {}
    stored = config.get("browser_allowed_actions") if isinstance(config, dict) else None
    if isinstance(stored, list):
        return set(stored)
    return {
        item.strip()
        for item in os.getenv("BROWSER_ALLOWED_ACTIONS", "read").split(",")
        if item.strip()
    }


class BrowserPolicyUpdate(BaseModel):
    domains: list[str] = Field(default_factory=list, max_length=100)
    actions: list[Literal["read", "fill", "select", "click", "press", "submit"]] = Field(
        default_factory=lambda: ["read"], max_length=6
    )


def normalize_browser_policy(payload: BrowserPolicyUpdate) -> tuple[list[str], list[str]]:
    normalized = sorted({domain.strip().casefold() for domain in payload.domains})
    hostname_pattern = re.compile(
        r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)(?:\.(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?))*$"
    )
    if any(not hostname_pattern.fullmatch(domain) for domain in normalized):
        raise HTTPException(422, "Whitelist chỉ nhận hostname chính xác, không wildcard")
    if "read" not in payload.actions:
        raise HTTPException(422, "Hành động cần có quyền read trên website")
    return normalized, sorted(set(payload.actions))


@app.get("/config/browser-policy")
async def get_browser_policy(
    x_internal_token: str | None = Header(default=None),
) -> dict[str, object]:
    _auth(x_internal_token)
    path = resolve_config_file()
    try:
        config = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        config = {}
    if not isinstance(config, dict):
        config = {}
    domains = config.get("browser_allowed_domains")
    actions = config.get("browser_allowed_actions")
    if not isinstance(domains, list):
        domains = [
            item.strip().casefold()
            for item in os.getenv("BROWSER_ALLOWED_DOMAINS", "").split(",")
            if item.strip()
        ]
    if not isinstance(actions, list):
        actions = sorted(_allowed_actions())
    return {
        "domains": domains,
        "actions": actions,
        "source": "file" if "browser_allowed_domains" in config else "environment",
    }


@app.put("/config/browser-policy")
async def set_browser_policy(
    payload: BrowserPolicyUpdate, x_internal_token: str | None = Header(default=None)
) -> dict[str, object]:
    _auth(x_internal_token)
    normalized, actions = normalize_browser_policy(payload)
    path = resolve_config_file()
    config = yaml.safe_load(path.read_text(encoding="utf-8")) if path.is_file() else {}
    config = config if isinstance(config, dict) else {}
    config["browser_allowed_domains"] = normalized
    config["browser_allowed_actions"] = actions
    path.parent.mkdir(parents=True, exist_ok=True)
    content = yaml.safe_dump(config, sort_keys=False, allow_unicode=True)
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=path.parent,
        prefix=".browser-policy.",
        suffix=".tmp",
        delete=False,
    ) as stream:
        stream.write(content)
        temporary = Path(stream.name)
    temporary.replace(path)
    return {"domains": normalized, "actions": actions, "source": "file"}


@app.post("/browser/read")
async def browser_read(
    payload: BrowserReadRequest, x_internal_token: str | None = Header(default=None)
) -> dict[str, object]:
    _auth(x_internal_token)
    services = _allowed_services()
    if not authorize_url(payload.url, services, "read"):
        raise HTTPException(403, "Website không nằm trong whitelist")
    endpoint = os.getenv("CHROME_CDP_URL", "http://127.0.0.1:9222")
    try:
        from playwright.async_api import async_playwright

        async with async_playwright() as playwright:
            browser = await playwright.chromium.connect_over_cdp(endpoint)
            if not browser.contexts:
                raise RuntimeError("Chrome has no browser context")
            context = browser.contexts[0]
            page = await context.new_page()
            try:

                async def route_guard(route):
                    request_url = route.request.url
                    if request_url.startswith(("data:", "blob:")):
                        await route.continue_()
                    elif authorize_url(request_url, services, "read"):
                        await route.continue_()
                    else:
                        await route.abort()

                await page.route("**/*", route_guard)
                await page.goto(payload.url, wait_until="domcontentloaded", timeout=30000)
                if not authorize_url(page.url, services, "read"):
                    raise HTTPException(403, "Website đã chuyển hướng ra ngoài whitelist")
                title = await page.title()
                text = await page.locator("body").inner_text(timeout=10000)
                return {
                    "ok": True,
                    "url": page.url,
                    "title": title[:300],
                    "text": text[: payload.max_chars],
                    "truncated": len(text) > payload.max_chars,
                }
            finally:
                await page.close()
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(503, "Không thể đọc trang Chrome được phép") from exc


class BrowserActionPlan(BaseModel):
    platform: Literal["telegram", "discord"]
    platform_user_id: int = Field(gt=0)
    url: str = Field(min_length=9, max_length=2048)
    action: Literal["fill", "click", "press", "select", "submit"]
    selector: str = Field(min_length=1, max_length=500)
    value: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def validate_action_value(self):
        if self.action in {"fill", "press", "select"} and self.value is None:
            raise ValueError("value is required for this action")
        return self


class BrowserConfirmRequest(BaseModel):
    platform: Literal["telegram", "discord"]
    platform_user_id: int = Field(gt=0)
    code: str = Field(pattern=r"^[A-Z0-9]{8}$")


class BrowserConfirmLatestRequest(BaseModel):
    platform: Literal["telegram", "discord"]
    platform_user_id: int = Field(gt=0)


_pending: dict[str, tuple[BrowserActionPlan, datetime]] = {}


@app.post("/browser/plan")
async def browser_plan(
    payload: BrowserActionPlan, x_internal_token: str | None = Header(default=None)
) -> dict[str, object]:
    _auth(x_internal_token)
    services = _allowed_services()
    configured_actions = _allowed_actions()
    if payload.action not in configured_actions or not authorize_url(payload.url, services, "read"):
        raise HTTPException(403, "Website hoặc hành động không nằm trong whitelist")
    if payload.action in {"fill", "select"}:
        try:
            from playwright.async_api import async_playwright

            async with async_playwright() as playwright:
                browser = await playwright.chromium.connect_over_cdp(
                    os.getenv("CHROME_CDP_URL", "http://127.0.0.1:9222")
                )
                if not browser.contexts:
                    raise RuntimeError("Chrome has no browser context")
                page = await browser.contexts[0].new_page()

                async def route_guard(route):
                    if authorize_url(route.request.url, services, "read"):
                        await route.continue_()
                    else:
                        await route.abort()

                await page.route("**/*", route_guard)
                await page.goto(payload.url, wait_until="domcontentloaded", timeout=30000)
                if not authorize_url(page.url, services, "read"):
                    await page.close()
                    raise HTTPException(403, "Trang đã chuyển hướng ra ngoài whitelist")
                target = page.locator(payload.selector).first
                if payload.action == "fill":
                    await target.fill(payload.value or "", timeout=10000)
                else:
                    await target.select_option(payload.value or "", timeout=10000)
                title = (await page.title())[:300]
                text = (await page.locator("body").inner_text())[:6000]
                return {
                    "ok": True,
                    "draft_only": True,
                    "url": page.url,
                    "title": title,
                    "text": text,
                }
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(503, "Chrome không thể chuẩn bị bản nháp") from exc
    now = datetime.now(UTC)
    for expired in [key for key, (_, expiry) in _pending.items() if expiry <= now]:
        _pending.pop(expired, None)
    code = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(8))
    _pending[code] = (payload, datetime.now(UTC) + timedelta(minutes=10))
    summary = (
        f"{payload.action} trên {urlparse(payload.url).hostname}, selector {payload.selector[:120]}"
    )
    return {"code": code, "summary": summary, "expires_in_seconds": 600}


@app.post("/browser/confirm")
async def browser_confirm(
    payload: BrowserConfirmRequest, x_internal_token: str | None = Header(default=None)
) -> dict[str, object]:
    _auth(x_internal_token)
    planned = _pending.pop(payload.code, None)
    if planned is None:
        raise HTTPException(404, "Mã xác nhận không hợp lệ hoặc đã dùng")
    plan, expires = planned
    if datetime.now(UTC) >= expires:
        raise HTTPException(410, "Mã xác nhận đã hết hạn")
    if (plan.platform, plan.platform_user_id) != (payload.platform, payload.platform_user_id):
        raise HTTPException(403, "Mã xác nhận thuộc về người dùng khác")
    services = _allowed_services()
    if not authorize_url(plan.url, services, "read"):
        raise HTTPException(403, "Website không còn nằm trong whitelist")
    if plan.action not in _allowed_actions():
        raise HTTPException(403, "Hành động không còn nằm trong chính sách trình duyệt")
    endpoint = os.getenv("CHROME_CDP_URL", "http://127.0.0.1:9222")
    try:
        from playwright.async_api import async_playwright

        async with async_playwright() as playwright:
            browser = await playwright.chromium.connect_over_cdp(endpoint)
            context = browser.contexts[0]
            page = await context.new_page()
            try:

                async def route_guard(route):
                    if authorize_url(route.request.url, services, "read"):
                        await route.continue_()
                    else:
                        await route.abort()

                await page.route("**/*", route_guard)
                await page.goto(plan.url, wait_until="domcontentloaded", timeout=30000)
                if not authorize_url(page.url, services, "read"):
                    raise HTTPException(403, "Trang đã chuyển hướng ra ngoài whitelist")
                target = page.locator(plan.selector).first
                if plan.action == "fill":
                    await target.fill(plan.value or "", timeout=10000)
                elif plan.action == "click":
                    await target.click(timeout=10000)
                elif plan.action == "press":
                    await target.press(plan.value or "Enter", timeout=10000)
                elif plan.action == "select":
                    await target.select_option(plan.value or "", timeout=10000)
                elif plan.action == "submit":
                    await target.click(timeout=10000)
                return {
                    "ok": True,
                    "url": page.url,
                    "title": (await page.title())[:300],
                    "text": (await page.locator("body").inner_text())[:6000],
                }
            finally:
                await page.close()
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(503, "Chrome không thể thực hiện hành động đã xác nhận") from exc


@app.post("/browser/confirm-latest")
async def browser_confirm_latest(
    payload: BrowserConfirmLatestRequest,
    x_internal_token: str | None = Header(default=None),
) -> dict[str, object]:
    _auth(x_internal_token)
    candidates = [
        (code, plan, expiry)
        for code, (plan, expiry) in _pending.items()
        if (plan.platform, plan.platform_user_id) == (payload.platform, payload.platform_user_id)
        and expiry > datetime.now(UTC)
    ]
    if not candidates:
        raise HTTPException(404, "Không có thao tác nào đang chờ xác nhận")
    code, _, _ = max(candidates, key=lambda item: item[2])
    return await browser_confirm(
        BrowserConfirmRequest(
            platform=payload.platform,
            platform_user_id=payload.platform_user_id,
            code=code,
        ),
        x_internal_token,
    )
