"""Chrome CDP access with a deny-by-default domain allowlist.

Plans that change a page are stored and confirmed by Core; this service only validates
them and runs them once Core sends them back.
"""

from __future__ import annotations

import os
import re
import tempfile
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


BrowserStepAction = Literal["fill", "click", "press", "select", "submit"]
SUBMITTING_ACTIONS = frozenset({"click", "press", "submit"})


class BrowserStep(BaseModel):
    action: BrowserStepAction
    selector: str = Field(min_length=1, max_length=500)
    value: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def validate_action_value(self):
        if self.action in {"fill", "press", "select"} and self.value is None:
            raise ValueError("value is required for this action")
        return self


class BrowserActionPlan(BaseModel):
    """A plan Core stores encrypted and sends back unchanged after the user confirms it."""

    url: str = Field(min_length=9, max_length=2048)
    steps: list[BrowserStep] = Field(min_length=1, max_length=20)


def _check_plan_policy(plan: BrowserActionPlan) -> list[AllowedService]:
    services = _allowed_services()
    if not authorize_url(plan.url, services, "read"):
        raise HTTPException(403, "Website không nằm trong whitelist")
    configured_actions = _allowed_actions()
    refused = sorted({step.action for step in plan.steps} - configured_actions)
    if refused:
        raise HTTPException(403, "Hành động không nằm trong chính sách trình duyệt")
    return services


def _plan_summary(plan: BrowserActionPlan) -> str:
    host = urlparse(plan.url).hostname or "?"
    parts = []
    for step in plan.steps:
        label = f"{step.action} {step.selector[:80]}"
        if step.action in {"fill", "select"}:
            label += f" = {len(step.value or '')} ký tự"
        parts.append(label)
    return f"Trên {host}: " + "; ".join(parts)


@app.post("/browser/validate")
async def browser_validate(
    payload: BrowserActionPlan, x_internal_token: str | None = Header(default=None)
) -> dict[str, object]:
    """Check a plan against the whitelist without touching Chrome."""
    _auth(x_internal_token)
    _check_plan_policy(payload)
    return {
        "ok": True,
        "summary": _plan_summary(payload),
        "submits": any(step.action in SUBMITTING_ACTIONS for step in payload.steps),
    }


async def _run_step(page, step: BrowserStep) -> None:
    target = page.locator(step.selector).first
    if step.action in {"fill", "press"}:
        # Never type into password fields: sign-in is done by a person in Chrome.
        input_type = (await target.get_attribute("type", timeout=10000) or "").casefold()
        if input_type == "password":
            raise HTTPException(403, "Không điền ô mật khẩu; hãy tự đăng nhập trong Chrome")
    if step.action == "fill":
        await target.fill(step.value or "", timeout=10000)
    elif step.action == "select":
        await target.select_option(step.value or "", timeout=10000)
    elif step.action == "press":
        await target.press(step.value or "Enter", timeout=10000)
    else:
        await target.click(timeout=10000)


@app.post("/browser/execute")
async def browser_execute(
    payload: BrowserActionPlan, x_internal_token: str | None = Header(default=None)
) -> dict[str, object]:
    """Run a plan that Core has already confirmed; the whitelist is checked again here."""
    _auth(x_internal_token)
    services = _check_plan_policy(payload)
    submits = any(step.action in SUBMITTING_ACTIONS for step in payload.steps)
    endpoint = os.getenv("CHROME_CDP_URL", "http://127.0.0.1:9222")
    completed = 0
    try:
        from playwright.async_api import async_playwright

        async with async_playwright() as playwright:
            browser = await playwright.chromium.connect_over_cdp(endpoint)
            if not browser.contexts:
                raise RuntimeError("Chrome has no browser context")
            page = await browser.contexts[0].new_page()
            keep_open = False
            try:

                async def route_guard(route):
                    request_url = route.request.url
                    if request_url.startswith(("data:", "blob:")) or authorize_url(
                        request_url, services, "read"
                    ):
                        await route.continue_()
                    else:
                        await route.abort()

                await page.route("**/*", route_guard)
                await page.goto(payload.url, wait_until="domcontentloaded", timeout=30000)
                if not authorize_url(page.url, services, "read"):
                    raise HTTPException(403, "Trang đã chuyển hướng ra ngoài whitelist")
                for step in payload.steps:
                    await _run_step(page, step)
                    completed += 1
                if submits:
                    try:
                        await page.wait_for_load_state("domcontentloaded", timeout=10000)
                    except Exception:
                        pass
                    if not authorize_url(page.url, services, "read"):
                        raise HTTPException(403, "Trang đã chuyển hướng ra ngoài whitelist")
                result = {
                    "ok": True,
                    "url": page.url,
                    "title": (await page.title())[:300],
                    "text": (await page.locator("body").inner_text(timeout=10000))[:6000],
                    "steps_completed": completed,
                    "submitted": submits,
                    # A plan without a submitting step is a draft: the tab stays open in
                    # Chrome so a person can review and submit it.
                    "draft_left_open": not submits,
                }
                keep_open = not submits
                return result
            finally:
                if not keep_open:
                    await page.close()
    except HTTPException as exc:
        raise HTTPException(
            exc.status_code, exc.detail, headers={"X-Steps-Completed": str(completed)}
        ) from exc
    except Exception as exc:
        raise HTTPException(
            503,
            "Chrome không thể thực hiện thao tác đã xác nhận",
            headers={"X-Steps-Completed": str(completed)},
        ) from exc
