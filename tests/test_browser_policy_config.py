from __future__ import annotations

import pytest
from fastapi import HTTPException

from apps.desktop_agent.browser import BrowserPolicyUpdate, normalize_browser_policy


def test_browser_policy_normalizes_exact_hostnames_and_actions() -> None:
    domains, actions = normalize_browser_policy(
        BrowserPolicyUpdate(
            domains=["HR.Example.vn", "hr.example.vn"],
            actions=["read", "fill", "read"],
        )
    )

    assert domains == ["hr.example.vn"]
    assert actions == ["fill", "read"]


@pytest.mark.parametrize(
    "domain",
    [
        "https://hr.example.vn",
        "*.example.vn",
        "hr.example.vn:443",
        "hr.example.vn/path",
        "-host.example.vn",
    ],
)
def test_browser_policy_rejects_urls_ports_wildcards_and_invalid_hosts(domain: str) -> None:
    with pytest.raises(HTTPException) as error:
        normalize_browser_policy(BrowserPolicyUpdate(domains=[domain], actions=["read"]))

    assert error.value.status_code == 422


def test_browser_policy_requires_read_action() -> None:
    with pytest.raises(HTTPException, match="cần có quyền read"):
        normalize_browser_policy(BrowserPolicyUpdate(domains=[], actions=["click"]))
