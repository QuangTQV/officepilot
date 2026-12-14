"""Provider-neutral public web search using a configured SearXNG endpoint."""

from __future__ import annotations

import os
from typing import Any

import httpx


async def web_search(query: str, limit: int = 5) -> list[dict[str, str]]:
    provider = os.getenv("SEARCH_PROVIDER", "none").casefold()
    base_url = os.getenv("SEARCH_BASE_URL", "").rstrip("/")
    if provider != "searxng" or not base_url:
        raise RuntimeError("Web search is not configured")
    async with httpx.AsyncClient(timeout=15) as client:
        response = await client.get(
            f"{base_url}/search",
            params={"q": query, "format": "json", "safesearch": 2},
        )
        response.raise_for_status()
    data: dict[str, Any] = response.json()
    results = data.get("results", [])
    return [
        {
            "title": str(item.get("title", ""))[:300],
            "url": str(item.get("url", ""))[:2000],
            "snippet": str(item.get("content", ""))[:1200],
        }
        for item in results[: max(1, min(limit, 10))]
        if isinstance(item, dict)
    ]
