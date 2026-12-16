import sys
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.desktop_agent import browser, service


class _Locator:
    def __init__(self, page: "_Page") -> None:
        self.page = page
        self.first = self

    async def fill(self, value: str, timeout: int) -> None:
        self.page.filled = value

    async def select_option(self, value: str, timeout: int) -> None:
        self.page.filled = value

    async def inner_text(self) -> str:
        return "Customer name:"


class _Page:
    def __init__(self) -> None:
        self.url = ""
        self.filled: str | None = None

    async def route(self, _pattern: str, _handler) -> None:
        return None

    async def goto(self, url: str, **_kwargs) -> None:
        self.url = url

    def locator(self, _selector: str) -> _Locator:
        return _Locator(self)

    async def title(self) -> str:
        return "Form"

    async def close(self) -> None:
        return None


class _Playwright:
    def __init__(self, page: _Page) -> None:
        context = types.SimpleNamespace(new_page=self._new_page)
        self._page = page
        self.chromium = types.SimpleNamespace(connect_over_cdp=self._connect)
        self._browser = types.SimpleNamespace(contexts=[context])

    async def _new_page(self) -> _Page:
        return self._page

    async def _connect(self, _endpoint: str):
        return self._browser

    async def __aenter__(self) -> "_Playwright":
        return self

    async def __aexit__(self, *_exc) -> None:
        return None


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    config = tmp_path / "desktop.yaml"
    config.write_text(
        "browser_allowed_domains: [forms.example.test]\n"
        "browser_allowed_actions: [read, fill, click]\n"
    )
    monkeypatch.setenv("DESKTOP_AGENT_CONFIG_FILE", str(config))
    monkeypatch.setattr(service, "TOKEN", "test-token")
    page = _Page()
    fake = types.ModuleType("playwright.async_api")
    fake.async_playwright = lambda: _Playwright(page)
    monkeypatch.setitem(sys.modules, "playwright.async_api", fake)
    with TestClient(service.app) as test_client:
        yield test_client, page
    browser._pending.clear()


def _plan(client: TestClient, **overrides) -> object:
    body = {
        "platform": "telegram",
        "platform_user_id": 111,
        "url": "https://forms.example.test/form",
        "action": "fill",
        "selector": "input[name=custname]",
        "value": "Nguyễn Văn Demo",
    }
    body.update(overrides)
    return client.post("/browser/plan", json=body, headers={"X-Internal-Token": "test-token"})


def test_fill_draft_returns_the_page_without_a_server_error(client):
    test_client, page = client
    response = _plan(test_client)
    assert response.status_code == 200, response.text
    assert response.json()["ok"] is True and response.json()["draft_only"] is True
    assert page.filled == "Nguyễn Văn Demo"


def test_click_still_needs_a_confirmation_code(client):
    test_client, page = client
    response = _plan(test_client, action="click", selector="button", value=None)
    assert response.status_code == 200, response.text
    assert len(response.json()["code"]) == 8
    assert page.filled is None


def test_plan_outside_the_whitelist_is_refused(client):
    test_client, _ = client
    response = _plan(test_client, url="https://other.example.test/form")
    assert response.status_code == 403


def test_browser_routes_are_served_when_run_as_a_module():
    # ``python -m apps.desktop_agent.service`` must serve the app that has the browser routes.
    source = Path(service.__file__).read_text(encoding="utf-8")
    assert '"apps.desktop_agent.service:app"' in source.split('if __name__ == "__main__":')[1]
    assert any(getattr(route, "path", "") == "/browser/plan" for route in service.app.routes)
