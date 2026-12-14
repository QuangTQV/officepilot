from __future__ import annotations

import asyncio
import os
import logging

import httpx

from apps.core.app.config import get_settings

logger = logging.getLogger("officepilot.heartbeat")


async def heartbeat_loop(component: str, status_value: str = "healthy") -> None:
    settings = get_settings()
    token = settings.internal_token.get_secret_value()
    base_url = os.getenv("CORE_API_URL", "http://127.0.0.1:8000/api/v1").rstrip("/")
    if not token:
        logger.warning("Heartbeat disabled because INTERNAL_TOKEN is missing")
        return
    async with httpx.AsyncClient(timeout=5) as client:
        while True:
            try:
                await client.post(
                    f"{base_url}/internal/heartbeats",
                    headers={"X-Internal-Token": token},
                    json={"component": component, "status": status_value, "details": {}},
                )
            except httpx.HTTPError:
                logger.warning("Heartbeat delivery failed for %s", component)
            await asyncio.sleep(30)
