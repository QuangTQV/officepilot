"""Provider-neutral public web search using SearXNG or Exa."""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

import httpx

_EXA_DEFAULT_URL = "https://api.exa.ai"


def _normalize_results(
    items: Any,
    limit: int,
    snippet_fn: Callable[[dict[str, Any]], str],
) -> list[dict[str, str]]:
    if not isinstance(items, list):
        return []
    return [
        {
            "title": str(item.get("title") or "")[:300],
            "url": str(item.get("url") or "")[:2000],
            "snippet": snippet_fn(item)[:1200],
        }
        for item in items[:limit]
        if isinstance(item, dict)
    ]


def _exa_snippet(item: dict[str, Any]) -> str:
    highlights = item.get("highlights")
    if isinstance(highlights, list):
        joined = " ... ".join(str(part).strip() for part in highlights if str(part).strip())
        if joined:
            return joined
    return str(item.get("text") or item.get("summary") or "")


async def _search_searxng(query: str, limit: int) -> list[dict[str, str]]:
    base_url = os.getenv("SEARCH_BASE_URL", "").strip().rstrip("/")
    if not base_url:
        raise RuntimeError("Web search is not configured")
    async with httpx.AsyncClient(timeout=15) as client:
        response = await client.get(
            f"{base_url}/search",
            params={"q": query, "format": "json", "safesearch": 2},
        )
        response.raise_for_status()
    data: dict[str, Any] = response.json()
    return _normalize_results(
        data.get("results", []),
        limit,
        lambda item: str(item.get("content") or ""),
    )


async def _search_exa(query: str, limit: int) -> list[dict[str, str]]:
    api_key = os.getenv("EXA_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("Web search is not configured")
    base_url = (os.getenv("EXA_BASE_URL", "").strip() or _EXA_DEFAULT_URL).rstrip("/")
    search_type = os.getenv("EXA_SEARCH_TYPE", "auto").strip() or "auto"
    async with httpx.AsyncClient(timeout=15) as client:
        response = await client.post(
            f"{base_url}/search",
            headers={
                "x-api-key": api_key,
                "Content-Type": "application/json",
            },
            json={
                "query": query,
                "type": search_type,
                "numResults": limit,
                "contents": {"highlights": {"maxCharacters": 1200}},
            },
        )
        response.raise_for_status()
    data: dict[str, Any] = response.json()
    return _normalize_results(data.get("results", []), limit, _exa_snippet)


async def web_search(query: str, limit: int = 5) -> list[dict[str, str]]:
    provider = os.getenv("SEARCH_PROVIDER", "none").strip().casefold()
    clamped = max(1, min(limit, 10))
    if provider == "searxng":
        return await _search_searxng(query, clamped)
    if provider == "exa":
        return await _search_exa(query, clamped)
    raise RuntimeError("Web search is not configured")
