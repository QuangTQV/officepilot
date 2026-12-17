"""Gmail through the HR person's own signed-in Chrome, as a person would use it.

Two fixed procedures, no free-form browsing: list and read the messages matching a
search, and reply inside one thread. Both only open https://mail.google.com, reuse the
existing Chrome session (cookies are never read), and close their tab afterwards. The
reply is sent only after the visible recipients are exactly the expected address.
No language model drives these steps; Core decides when they run.
"""

from __future__ import annotations

import os
import re
from urllib.parse import quote, urlparse

from fastapi import Header, HTTPException
from pydantic import BaseModel, Field

from apps.desktop_agent.service import _auth, app

GMAIL_HOST = "mail.google.com"
# Gmail pages load scripts, fonts and avatars from these Google domains.
GOOGLE_ASSET_SUFFIXES = (
    ".google.com",
    ".gstatic.com",
    ".googleusercontent.com",
    ".googleapis.com",
)
ACCOUNT_PATTERN = r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$"
THREAD_ID = re.compile(r"^[A-Za-z0-9_-]{6,64}$")
MAX_BODY_CHARS = 100_000


class GmailFetchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    account: str | None = Field(default=None, pattern=ACCOUNT_PATTERN)
    max_messages: int = Field(default=20, ge=1, le=50)


class GmailReplyRequest(BaseModel):
    thread_id: str = Field(pattern=r"^[A-Za-z0-9_-]{6,64}$")
    expected_recipient: str = Field(pattern=ACCOUNT_PATTERN, max_length=254)
    body: str = Field(min_length=1, max_length=5000)
    account: str | None = Field(default=None, pattern=ACCOUNT_PATTERN)


def gmail_base(account: str | None) -> str:
    if account:
        return f"https://{GMAIL_HOST}/mail/?authuser={quote(account)}"
    return f"https://{GMAIL_HOST}/mail/u/0/"


def search_url(account: str | None, query: str) -> str:
    return f"{gmail_base(account)}#search/{quote(query, safe='')}"


def thread_url(account: str | None, thread_id: str) -> str:
    return f"{gmail_base(account)}#all/{thread_id}"


def allowed_request(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.scheme in {"data", "blob"}:
        return True
    host = (parsed.hostname or "").casefold()
    return parsed.scheme == "https" and (
        host == "google.com" or any(host.endswith(suffix) for suffix in GOOGLE_ASSET_SUFFIXES)
    )


def on_gmail(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme == "https" and (parsed.hostname or "").casefold() == GMAIL_HOST


def recipients_match(found: set[str], expected: str) -> bool:
    return {value.strip().casefold() for value in found if value.strip()} == {expected.casefold()}


async def _open_gmail_page(playwright, url: str):
    browser = await playwright.chromium.connect_over_cdp(
        os.getenv("CHROME_CDP_URL", "http://127.0.0.1:9222")
    )
    if not browser.contexts:
        raise RuntimeError("Chrome has no browser context")
    page = await browser.contexts[0].new_page()

    async def route_guard(route):
        if allowed_request(route.request.url):
            await route.continue_()
        else:
            await route.abort()

    await page.route("**/*", route_guard)
    await page.goto(url, wait_until="domcontentloaded", timeout=45000)
    if not on_gmail(page.url):
        await page.close()
        raise HTTPException(412, "Chrome chưa đăng nhập Gmail; hãy tự đăng nhập rồi thử lại")
    await page.locator("div[role=main]").first.wait_for(timeout=30000)
    return page


async def _read_open_thread(page) -> dict[str, str] | None:
    await page.locator("h2.hP").first.wait_for(timeout=20000)
    subject = (await page.locator("h2.hP").first.inner_text()).strip()
    message = page.locator("div.adn[data-legacy-message-id]").last
    message_id = await message.get_attribute("data-legacy-message-id")
    if not message_id:
        return None
    sender = message.locator("span.gD[email]").first
    sender_email = await sender.get_attribute("email") or ""
    sender_name = (await sender.inner_text()).strip()
    date_title = await message.locator("span.g3[title]").first.get_attribute("title") or ""
    body = await message.locator("div.a3s").first.inner_text()
    return {
        "message_id": message_id,
        "subject": subject[:1000],
        "from_address": f"{sender_name} <{sender_email}>"[:320] if sender_email else "",
        "date_text": date_title[:120],
        "body": body[:MAX_BODY_CHARS],
    }


@app.post("/gmail/fetch")
async def gmail_fetch(
    payload: GmailFetchRequest, x_internal_token: str | None = Header(default=None)
) -> dict[str, object]:
    """Messages matching the search; opening a thread marks it read, as a person would."""
    _auth(x_internal_token)
    try:
        from playwright.async_api import async_playwright

        async with async_playwright() as playwright:
            page = await _open_gmail_page(playwright, search_url(payload.account, payload.query))
            try:
                await page.wait_for_timeout(1500)  # let the result list render
                rows = page.locator("div[role=main] tr.zA")
                thread_ids: list[str] = []
                for index in range(min(await rows.count(), payload.max_messages)):
                    marker = rows.nth(index).locator("[data-legacy-thread-id]").first
                    value = await marker.get_attribute("data-legacy-thread-id")
                    if value and THREAD_ID.fullmatch(value) and value not in thread_ids:
                        thread_ids.append(value)
                messages: list[dict[str, str]] = []
                for thread_id in thread_ids:
                    await page.goto(thread_url(payload.account, thread_id), timeout=45000)
                    if not on_gmail(page.url):
                        break
                    item = await _read_open_thread(page)
                    if item and item["from_address"]:
                        messages.append({**item, "thread_id": thread_id})
                return {"ok": True, "messages": messages}
            finally:
                await page.close()
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(503, "Không đọc được Gmail trong Chrome") from exc


async def _visible_recipients(compose) -> set[str]:
    found: set[str] = set()
    chips = compose.locator("[email], [data-hovercard-id]")
    for index in range(await chips.count()):
        chip = chips.nth(index)
        for attribute in ("email", "data-hovercard-id"):
            value = await chip.get_attribute(attribute)
            if value and "@" in value:
                found.add(value)
    return found


@app.post("/gmail/reply")
async def gmail_reply(
    payload: GmailReplyRequest, x_internal_token: str | None = Header(default=None)
) -> dict[str, object]:
    """Reply in one thread; refuse to send unless the only recipient is the expected one."""
    _auth(x_internal_token)
    try:
        from playwright.async_api import async_playwright

        async with async_playwright() as playwright:
            page = await _open_gmail_page(
                playwright, thread_url(payload.account, payload.thread_id)
            )
            try:
                await page.locator("h2.hP").first.wait_for(timeout=20000)
                reply = page.locator(
                    "span.ams.bkH, [role=button][aria-label='Reply'], "
                    "[role=button][aria-label='Trả lời']"
                ).first
                await reply.click(timeout=10000)
                compose = page.locator("div.M9").last
                textbox = compose.locator("div[contenteditable=true][role=textbox]").first
                await textbox.wait_for(timeout=15000)
                found = await _visible_recipients(compose)
                if not recipients_match(found, payload.expected_recipient):
                    discard = compose.locator(
                        "[role=button][aria-label^='Discard'], [role=button][aria-label^='Hủy']"
                    ).first
                    try:
                        await discard.click(timeout=3000)
                    except Exception:
                        pass
                    raise HTTPException(
                        409, "Người nhận trong Gmail không khớp người gửi email gốc; chưa gửi"
                    )
                await textbox.fill(payload.body, timeout=10000)
                await compose.locator("div[role=button].T-I.aoO").first.click(timeout=10000)
                await textbox.wait_for(state="detached", timeout=20000)
                return {"ok": True, "thread_id": payload.thread_id}
            finally:
                await page.close()
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(503, "Chrome chưa gửi được email qua Gmail") from exc
