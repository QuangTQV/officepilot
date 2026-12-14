"""Allowlist checks for browser actions; an empty allowlist disables browsing."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlparse

ALLOWED_ACTIONS = frozenset({"read", "fill", "click", "download", "upload", "submit"})


@dataclass(frozen=True, slots=True)
class AllowedService:
    domain: str
    actions: frozenset[str]
    active: bool = True


def authorize_url(url: str, services: list[AllowedService], action: str = "read") -> bool:
    """Allow only HTTPS exact hosts listed by an active service."""
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        return False
    host = parsed.hostname.rstrip(".").casefold()
    for service in services:
        domain = service.domain.strip().rstrip(".").casefold()
        if service.active and host == domain and action in service.actions:
            return action in ALLOWED_ACTIONS
    return False
