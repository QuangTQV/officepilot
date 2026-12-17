import json
from typing import Any

import httpx
import pytest

from packages.llm_gateway import search


def _patch_mock_client(
    monkeypatch: pytest.MonkeyPatch,
    handler: Any,
) -> None:
    transport = httpx.MockTransport(handler)
    real_async_client = httpx.AsyncClient

    def _client_factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = transport
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr("packages.llm_gateway.search.httpx.AsyncClient", _client_factory)


@pytest.mark.asyncio
async def test_web_search_exa_posts_highlights_and_normalizes_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[tuple[str, str, dict[str, str], dict[str, Any]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(
            (
                request.method,
                str(request.url),
                dict(request.headers),
                json.loads(request.content.decode("utf-8")),
            )
        )
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "A" * 400,
                        "url": "https://example.com/" + ("x" * 2100),
                        "highlights": ["Điều 115", "  nghỉ 03 ngày  ", ""],
                    },
                    {
                        "title": "Fallback text item",
                        "url": "https://example.com/2",
                        "highlights": [],
                        "text": "B" * 1500,
                    },
                    "ignore-non-dict",
                ]
            },
        )

    _patch_mock_client(monkeypatch, handler)
    monkeypatch.setenv("SEARCH_PROVIDER", "EXA")
    monkeypatch.setenv("EXA_API_KEY", "test-exa-key")
    monkeypatch.delenv("EXA_BASE_URL", raising=False)
    monkeypatch.delenv("EXA_SEARCH_TYPE", raising=False)

    results = await search.web_search("Bộ luật Lao động 2019", limit=25)

    assert len(captured) == 1
    method, url, headers, body = captured[0]
    assert method == "POST"
    assert url == "https://api.exa.ai/search"
    assert headers["x-api-key"] == "test-exa-key"
    assert body == {
        "query": "Bộ luật Lao động 2019",
        "type": "auto",
        "numResults": 10,
        "contents": {"highlights": {"maxCharacters": 1200}},
    }

    assert len(results) == 2
    assert len(results[0]["title"]) == 300
    assert len(results[0]["url"]) == 2000
    assert results[0]["snippet"] == "Điều 115 ... nghỉ 03 ngày"
    assert results[1]["title"] == "Fallback text item"
    assert len(results[1]["snippet"]) == 1200


@pytest.mark.asyncio
async def test_web_search_exa_respects_overrides_and_clamps_minimum_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[tuple[str, dict[str, Any]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), json.loads(request.content.decode("utf-8"))))
        return httpx.Response(
            200,
            json={"results": [{"title": None, "url": None, "summary": "ok"}]},
        )

    _patch_mock_client(monkeypatch, handler)
    monkeypatch.setenv("SEARCH_PROVIDER", "exa")
    monkeypatch.setenv("EXA_API_KEY", "test-exa-key")
    monkeypatch.setenv("EXA_BASE_URL", "https://exa.internal/")
    monkeypatch.setenv("EXA_SEARCH_TYPE", "neural")

    results = await search.web_search("labor law", limit=0)

    assert seen == [
        (
            "https://exa.internal/search",
            {
                "query": "labor law",
                "type": "neural",
                "numResults": 1,
                "contents": {"highlights": {"maxCharacters": 1200}},
            },
        )
    ]
    assert results == [{"title": "", "url": "", "snippet": "ok"}]


@pytest.mark.asyncio
async def test_web_search_exa_requires_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SEARCH_PROVIDER", "exa")
    monkeypatch.setenv("EXA_API_KEY", "   ")

    with pytest.raises(RuntimeError, match="Web search is not configured"):
        await search.web_search("test")


@pytest.mark.asyncio
async def test_web_search_searxng_works_and_requires_base_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_urls.append(str(request.url))
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "Result 1",
                        "url": "https://example.org/r1",
                        "content": "Public snippet",
                    }
                ]
            },
        )

    _patch_mock_client(monkeypatch, handler)
    monkeypatch.setenv("SEARCH_PROVIDER", "searxng")
    monkeypatch.setenv("SEARCH_BASE_URL", "https://search.example.com/")

    results = await search.web_search("holiday policy", limit=3)

    assert len(captured_urls) == 1
    assert captured_urls[0].startswith("https://search.example.com/search?")
    assert "format=json" in captured_urls[0]
    assert results == [
        {"title": "Result 1", "url": "https://example.org/r1", "snippet": "Public snippet"}
    ]

    monkeypatch.setenv("SEARCH_BASE_URL", "")
    with pytest.raises(RuntimeError, match="Web search is not configured"):
        await search.web_search("holiday policy")


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["", "none", "unknown"])
async def test_web_search_rejects_unconfigured_or_unknown_provider(
    monkeypatch: pytest.MonkeyPatch,
    provider: str,
) -> None:
    monkeypatch.setenv("SEARCH_PROVIDER", provider)

    with pytest.raises(RuntimeError, match="Web search is not configured"):
        await search.web_search("test")
