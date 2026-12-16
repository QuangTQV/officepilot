"""Reading links like a person: page text in parts, the links on it, linked documents."""

from apps.desktop_agent import browser
from apps.desktop_agent.browser_policy import AllowedService


def test_document_links_are_recognised_by_path_or_type():
    assert browser.document_kind("https://hr.example.test/quy-che.PDF") == "pdf"
    assert browser.document_kind("https://hr.example.test/x?id=1", "application/pdf") == "pdf"
    assert (
        browser.document_kind(
            "https://hr.example.test/dl",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet; charset=binary",
        )
        == "xlsx"
    )
    assert browser.document_kind("https://hr.example.test/page.html", "text/html") is None


def test_long_pages_are_read_in_parts():
    first = browser.page_slice("a" * 25, 0, 10)
    assert first["text"] == "a" * 10 and first["next_offset"] == 10 and first["truncated"]
    last = browser.page_slice("a" * 25, 20, 10)
    assert last["text"] == "a" * 5 and "next_offset" not in last and not last["truncated"]


def test_links_are_marked_by_the_whitelist():
    services = [AllowedService("hr.example.test", frozenset({"read"}))]
    links = browser.collect_links(
        [
            {"href": "https://hr.example.test/a#top", "text": "  Quy   chế  "},
            {"href": "https://hr.example.test/a", "text": "trùng"},
            {"href": "https://other.example/b", "text": "Ngoài"},
            {"href": "javascript:alert(1)", "text": "x"},
            {"href": "mailto:a@b.test", "text": "mail"},
        ],
        services,
    )
    assert links == [
        {"text": "Quy chế", "url": "https://hr.example.test/a", "allowed": True},
        {"text": "Ngoài", "url": "https://other.example/b", "allowed": False},
    ]
