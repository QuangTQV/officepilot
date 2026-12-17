import sys
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.desktop_agent import browser, service


class _Locator:
    def __init__(self, page: "_Page", selector: str) -> None:
        self.page = page
        self.selector = selector
        self.first = self

    async def count(self) -> int:
        return 0 if "missing" in self.selector else 1

    async def evaluate(self, _script: str, value: str) -> bool:
        return value in {"A", "B"}

    async def get_attribute(self, name: str, timeout: int) -> str | None:
        return "password" if "password" in self.selector else "text"

    async def fill(self, value: str, timeout: int) -> None:
        if "broken" in self.selector:
            raise TimeoutError("element did not become editable")
        self.page.events.append(("fill", self.selector, value))

    async def select_option(self, value: str, timeout: int) -> None:
        self.page.events.append(("select", self.selector, value))

    async def press(self, value: str, timeout: int) -> None:
        self.page.events.append(("press", self.selector, value))

    async def click(self, timeout: int) -> None:
        self.page.events.append(("click", self.selector, None))

    async def inner_text(self, timeout: int = 0) -> str:
        return "Kết quả"


class _Page:
    def __init__(self) -> None:
        self.url = ""
        self.events: list[tuple[str, str, str | None]] = []
        self.closed = False
        self.pages_opened = 0

    async def route(self, _pattern: str, _handler) -> None:
        return None

    async def goto(self, url: str, **_kwargs) -> None:
        self.url = url

    async def wait_for_load_state(self, *_args, **_kwargs) -> None:
        return None

    def locator(self, selector: str) -> _Locator:
        return _Locator(self, selector)

    async def title(self) -> str:
        return "Form"

    async def close(self) -> None:
        self.closed = True


class _Playwright:
    def __init__(self, page: _Page) -> None:
        context = types.SimpleNamespace(new_page=self._new_page)
        self._page = page
        self.chromium = types.SimpleNamespace(connect_over_cdp=self._connect)
        self._browser = types.SimpleNamespace(contexts=[context])

    async def _new_page(self) -> _Page:
        self._page.pages_opened += 1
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
        "browser_allowed_actions: [read, fill, click, select]\n"
    )
    monkeypatch.setenv("DESKTOP_AGENT_CONFIG_FILE", str(config))
    monkeypatch.setattr(service, "TOKEN", "test-token")
    page = _Page()
    fake = types.ModuleType("playwright.async_api")
    fake.async_playwright = lambda: _Playwright(page)
    monkeypatch.setitem(sys.modules, "playwright.async_api", fake)
    with TestClient(service.app) as test_client:
        yield test_client, page


HEADERS = {"X-Internal-Token": "test-token"}
FORM = "https://forms.example.test/form"


def _post(client: TestClient, endpoint: str, steps: list[dict], url: str = FORM):
    return client.post(endpoint, json={"url": url, "steps": steps}, headers=HEADERS)


def test_validate_checks_policy_and_selectors_without_acting(client):
    test_client, page = client
    response = _post(
        test_client,
        "/browser/validate",
        [
            {"action": "fill", "selector": "input[name=custname]", "value": "Nguyễn Văn Demo"},
            {"action": "click", "selector": "button[type=submit]"},
        ],
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["submits"] is True
    assert "forms.example.test" in body["summary"]
    # The summary tells the person what will happen without echoing typed values.
    assert "Nguyễn" not in body["summary"]
    # The page is opened only to look the selectors up: nothing is typed or clicked.
    assert page.pages_opened == 1 and page.events == [] and page.closed is True


def test_validate_lists_selectors_that_do_not_match_the_page(client):
    test_client, page = client
    response = _post(
        test_client,
        "/browser/validate",
        [
            {"action": "fill", "selector": "input[name=missing_name]", "value": "Demo"},
            {"action": "fill", "selector": "input[name=password]", "value": "x"},
            {"action": "select", "selector": "select[name=size]", "value": "Z"},
            {"action": "click", "selector": "button"},
            {"action": "fill", "selector": "input[name=missing_later]", "value": "x"},
        ],
    )
    assert response.status_code == 422
    problems = response.json()["detail"]["problems"]
    assert [p.split(" ", 2)[1] for p in problems] == ["1", "2", "3"]
    assert "không tìm thấy" in problems[0] and "mật khẩu" in problems[1]
    # Steps after the first click run on another page and are not checked.
    assert not any("missing_later" in p for p in problems)
    assert page.events == []


def test_form_fields_keep_structure_but_not_typed_values():
    fields = browser.clean_form_fields(
        [
            {
                "selector": 'input[name="custname"]',
                "tag": "input",
                "type": "text",
                "label": "Customer name",
                "required": True,
            },
            {"selector": 'input[name="pw"]', "tag": "input", "type": "password", "label": ""},
            {
                "selector": 'select[name="size"]',
                "tag": "select",
                "type": "select",
                "label": "Size",
                "options": ["s", "m"],
            },
            {"tag": "input"},
            "not a field",
        ]
    )
    assert [f["selector"] for f in fields] == [
        'input[name="custname"]',
        'input[name="pw"]',
        'select[name="size"]',
    ]
    assert "note" in fields[1] and fields[2]["options"] == ["s", "m"]


def test_execute_reports_which_step_failed(client):
    test_client, page = client
    response = _post(
        test_client,
        "/browser/execute",
        [
            {"action": "fill", "selector": "input[name=custname]", "value": "Demo"},
            {"action": "fill", "selector": "input[name=broken]", "value": "x"},
            {"action": "click", "selector": "button"},
        ],
    )
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail.startswith("Bước 2/3 (fill)") and "Chưa có bước bấm" in detail
    assert [event[0] for event in page.events] == ["fill"] and page.closed is True


def test_execute_runs_all_steps_on_one_page_and_closes_after_submitting(client):
    test_client, page = client
    response = _post(
        test_client,
        "/browser/execute",
        [
            {"action": "fill", "selector": "input[name=custname]", "value": "Demo"},
            {"action": "fill", "selector": "input[name=custtel]", "value": "0900000000"},
            {"action": "click", "selector": "button"},
        ],
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["steps_completed"] == 3 and body["submitted"] is True
    assert body["draft_left_open"] is False
    assert [event[0] for event in page.events] == ["fill", "fill", "click"]
    assert page.pages_opened == 1 and page.closed is True


def test_plan_without_a_submitting_step_leaves_the_draft_open(client):
    test_client, page = client
    response = _post(
        test_client,
        "/browser/execute",
        [{"action": "fill", "selector": "input[name=custname]", "value": "Demo"}],
    )
    assert response.status_code == 200, response.text
    assert response.json()["draft_left_open"] is True
    assert page.closed is False


def test_password_fields_are_never_filled(client):
    test_client, page = client
    response = _post(
        test_client,
        "/browser/execute",
        [{"action": "fill", "selector": "input[name=password]", "value": "secret"}],
    )
    assert response.status_code == 403
    assert page.events == [] and page.closed is True


def test_plans_outside_the_whitelist_or_policy_are_refused(client):
    test_client, page = client
    outside = _post(
        test_client,
        "/browser/execute",
        [{"action": "click", "selector": "button"}],
        url="https://other.example.test/form",
    )
    assert outside.status_code == 403
    not_allowed = _post(
        test_client, "/browser/validate", [{"action": "press", "selector": "input", "value": "x"}]
    )
    assert not_allowed.status_code == 403
    assert page.pages_opened == 0  # refused by policy before Chrome is touched


def test_execute_requires_the_internal_token(client):
    test_client, _ = client
    response = test_client.post(
        "/browser/execute", json={"url": FORM, "steps": [{"action": "click", "selector": "b"}]}
    )
    assert response.status_code == 401


def test_agent_keeps_no_pending_plans_in_memory():
    assert not hasattr(browser, "_pending")
    paths = {getattr(route, "path", "") for route in service.app.routes}
    assert {"/browser/validate", "/browser/execute"} <= paths
    assert not {"/browser/plan", "/browser/confirm", "/browser/confirm-latest"} & paths


def test_browser_routes_are_served_when_run_as_a_module():
    # ``python -m apps.desktop_agent.service`` must serve the app that has the browser routes.
    source = Path(service.__file__).read_text(encoding="utf-8")
    assert '"apps.desktop_agent.service:app"' in source.split('if __name__ == "__main__":')[1]
