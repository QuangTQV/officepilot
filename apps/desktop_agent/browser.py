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
    offset: int = Field(default=0, ge=0, le=400000)


DOCUMENT_TYPES = {
    "application/pdf": "pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
    "text/csv": "csv",
    "text/plain": "txt",
    "text/markdown": "md",
}
MAX_LINKS = 80


def document_kind(url: str, content_type: str = "") -> str | None:
    """The file type a link points to, from its path or the server's Content-Type."""
    kind = DOCUMENT_TYPES.get(content_type.split(";")[0].strip().casefold())
    if kind:
        return kind
    suffix = urlparse(url).path.rsplit(".", 1)[-1].casefold() if "." in urlparse(url).path else ""
    return suffix if suffix in {"pdf", "docx", "xlsx", "csv"} else None


def page_slice(text: str, offset: int, max_chars: int) -> dict[str, object]:
    piece = text[offset : offset + max_chars]
    result: dict[str, object] = {
        "text": piece,
        "total_chars": len(text),
        "truncated": offset + max_chars < len(text),
    }
    if offset + max_chars < len(text):
        result["next_offset"] = offset + max_chars
    return result


def collect_links(raw_links: list[dict], services: list[AllowedService]) -> list[dict]:
    """Links a reader would see: absolute HTTP(S), de-duplicated, marked if they may be opened."""
    seen: set[str] = set()
    links: list[dict] = []
    for item in raw_links:
        href = str(item.get("href") or "").split("#", 1)[0]
        if not href.startswith(("https://", "http://")) or href in seen or len(href) > 2048:
            continue
        seen.add(href)
        text = " ".join(str(item.get("text") or "").split())[:120]
        links.append({"text": text, "url": href, "allowed": authorize_url(href, services, "read")})
        if len(links) >= MAX_LINKS:
            break
    return links


async def _read_document(context, url: str, kind: str) -> str:
    """Download a document through Chrome's own session (no cookie is read here)."""
    import packages.file_reader as file_reader

    response = await context.request.get(url, timeout=45000, max_redirects=0)
    if not response.ok:
        raise HTTPException(502, "Website trả lỗi khi tải file")
    raw = await response.body()
    if len(raw) > file_reader.MAX_BYTES:
        raise HTTPException(413, "File vượt giới hạn 20 MB")
    try:
        return file_reader.extract(raw, f"document.{kind}").text
    except file_reader.FileReadError as exc:
        raise HTTPException(422, str(exc)) from exc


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


# Lists the form controls of a page so the agent can plan with real selectors instead of
# guessing them. Typed values are never read: only names, types, labels and option values.
FORM_FIELDS_JS = r"""
els => {
  const out = [];
  const quote = s => String(s).replace(/\\/g, '\\\\').replace(/"/g, '\\"');
  const byId = id => document.querySelectorAll('[id="' + quote(id) + '"]').length === 1;
  for (const el of els) {
    if (out.length >= 80) break;
    const tag = el.tagName.toLowerCase();
    let type = (el.getAttribute('type') || '').toLowerCase();
    if (!type) type = tag === 'button' ? 'submit' : (tag === 'input' ? 'text' : tag);
    if (type === 'hidden' || el.disabled) continue;
    const isButton = tag === 'button' || ['submit', 'button', 'reset'].includes(type);
    const name = el.getAttribute('name');
    let selector = null;
    if (el.id && byId(el.id)) selector = '[id="' + quote(el.id) + '"]';
    else if (name) {
      selector = tag + '[name="' + quote(name) + '"]';
      if ((type === 'radio' || type === 'checkbox') && el.getAttribute('value') !== null) {
        selector += '[value="' + quote(el.getAttribute('value')) + '"]';
      }
    }
    let label = '';
    if (el.id) {
      const tagged = document.querySelector('label[for="' + quote(el.id) + '"]');
      if (tagged) label = tagged.innerText;
    }
    if (!label && el.closest('label')) label = el.closest('label').innerText;
    if (!label) label = el.getAttribute('aria-label') || el.getAttribute('placeholder') || '';
    if (isButton) {
      const text = (el.innerText || (tag === 'input' ? el.value : '') || '').trim();
      if (!label) label = text;
      if (!selector && text) selector = tag + ':has-text("' + quote(text.slice(0, 60)) + '")';
    }
    if (!selector) continue;
    const item = {selector, tag, type, label: label.trim().slice(0, 120), required: !!el.required};
    if (type === 'radio' || type === 'checkbox') item.value = el.getAttribute('value');
    if (tag === 'select') item.options = Array.from(el.options).slice(0, 30).map(o => o.value);
    out.push(item);
  }
  return out;
}
"""


def clean_form_fields(raw: list[object]) -> list[dict[str, object]]:
    """Keep only well-formed field descriptions of bounded size."""
    fields: list[dict[str, object]] = []
    for item in raw[:80]:
        if not isinstance(item, dict) or not isinstance(item.get("selector"), str):
            continue
        field: dict[str, object] = {
            "selector": item["selector"][:300],
            "tag": str(item.get("tag", ""))[:20],
            "type": str(item.get("type", ""))[:20],
            "label": str(item.get("label", ""))[:120],
            "required": bool(item.get("required")),
        }
        if item.get("value") is not None:
            field["value"] = str(item["value"])[:120]
        if isinstance(item.get("options"), list):
            field["options"] = [str(option)[:120] for option in item["options"][:30]]
        if field["type"] == "password":
            field["note"] = "Không điền ô mật khẩu; người dùng tự đăng nhập trong Chrome."
        fields.append(field)
    return fields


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
                kind = document_kind(payload.url)
                if kind:
                    text = await _read_document(context, payload.url, kind)
                    return {
                        "ok": True,
                        "url": payload.url,
                        "kind": kind,
                        **page_slice(text, payload.offset, payload.max_chars),
                    }
                response = await page.goto(
                    payload.url, wait_until="domcontentloaded", timeout=30000
                )
                if not authorize_url(page.url, services, "read"):
                    raise HTTPException(403, "Website đã chuyển hướng ra ngoài whitelist")
                content_type = response.headers.get("content-type", "") if response else ""
                kind = document_kind(page.url, content_type)
                if kind and kind not in {"txt", "md"}:
                    text = await _read_document(context, page.url, kind)
                    return {
                        "ok": True,
                        "url": page.url,
                        "kind": kind,
                        **page_slice(text, payload.offset, payload.max_chars),
                    }
                title = await page.title()
                text = await page.locator("body").inner_text(timeout=10000)
                raw_links = await page.eval_on_selector_all(
                    "a[href]",
                    "els => els.slice(0, 400).map(a => ({href: a.href, text: a.innerText}))",
                )
                raw_fields = await page.eval_on_selector_all(
                    "input, textarea, select, button", FORM_FIELDS_JS
                )
                return {
                    "ok": True,
                    "url": page.url,
                    "kind": "page",
                    "title": title[:300],
                    **page_slice(text, payload.offset, payload.max_chars),
                    "links": collect_links(raw_links or [], services),
                    "form_fields": clean_form_fields(raw_fields or []),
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


async def _step_problem(page, index: int, step: BrowserStep) -> str | None:
    """Describe why a step cannot run on the page, without changing anything on it."""
    where = f"Bước {index} ({step.action} {step.selector[:80]})"
    try:
        locator = page.locator(step.selector)
        if await locator.count() == 0:
            return f"{where}: không tìm thấy phần tử này trên trang"
        target = locator.first
        if step.action in {"fill", "press"}:
            input_type = (await target.get_attribute("type", timeout=5000) or "").casefold()
            if input_type == "password":
                return f"{where}: không điền ô mật khẩu; người dùng tự đăng nhập trong Chrome"
        if step.action == "select":
            has_option = await target.evaluate(
                "(el, v) => el.tagName === 'SELECT' && "
                "Array.from(el.options).some(o => o.value === v || o.label === v)",
                step.value or "",
            )
            if not has_option:
                return f"{where}: ô chọn không có lựa chọn này"
    except HTTPException:
        raise
    except Exception:
        return f"{where}: selector không hợp lệ hoặc không đọc được"
    return None


async def _check_steps_on_page(plan: BrowserActionPlan, services) -> list[str]:
    endpoint = os.getenv("CHROME_CDP_URL", "http://127.0.0.1:9222")
    try:
        from playwright.async_api import async_playwright

        async with async_playwright() as playwright:
            browser = await playwright.chromium.connect_over_cdp(endpoint)
            if not browser.contexts:
                raise RuntimeError("Chrome has no browser context")
            page = await browser.contexts[0].new_page()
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
                await page.goto(plan.url, wait_until="domcontentloaded", timeout=30000)
                if not authorize_url(page.url, services, "read"):
                    raise HTTPException(403, "Trang đã chuyển hướng ra ngoài whitelist")
                problems = []
                for index, step in enumerate(plan.steps, 1):
                    # Steps after a click/submit run on whatever page that opens, which cannot
                    # be checked without clicking; only the steps up to it are verified.
                    problem = await _step_problem(page, index, step)
                    if problem:
                        problems.append(problem)
                    if step.action in SUBMITTING_ACTIONS:
                        break
                return problems
            finally:
                await page.close()
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(503, "Chrome chưa sẵn sàng để kiểm tra trang") from exc


@app.post("/browser/validate")
async def browser_validate(
    payload: BrowserActionPlan, x_internal_token: str | None = Header(default=None)
) -> dict[str, object]:
    """Check a plan against the whitelist and that its selectors exist, without acting."""
    _auth(x_internal_token)
    services = _check_plan_policy(payload)
    problems = await _check_steps_on_page(payload, services)
    if problems:
        raise HTTPException(
            422,
            {
                "message": "Kế hoạch chưa khớp với trang; chưa có gì được thực hiện.",
                "problems": problems[:20],
            },
        )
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
                submitted_before = False
                for index, step in enumerate(payload.steps, 1):
                    try:
                        await _run_step(page, step)
                    except HTTPException:
                        raise
                    except Exception as exc:
                        tail = (
                            "Một bước bấm/gửi trước đó đã chạy; hãy kiểm tra trang trong Chrome."
                            if submitted_before
                            else "Chưa có bước bấm hay gửi nào được thực hiện."
                        )
                        raise HTTPException(
                            422,
                            f"Bước {index}/{len(payload.steps)} ({step.action}) không thực "
                            f"hiện được trên trang. {tail}",
                        ) from exc
                    completed += 1
                    submitted_before = submitted_before or step.action in SUBMITTING_ACTIONS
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
