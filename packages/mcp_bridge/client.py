from __future__ import annotations

import asyncio
import ipaddress
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx


def _secret(reference: str | None) -> str | None:
    if not reference:
        return None
    if not re.fullmatch(r"[A-Z][A-Z0-9_]{1,100}", reference):
        raise ValueError("Invalid secret reference")
    return os.environ.get(reference)


def _safe_config(config: dict[str, Any]) -> dict[str, Any]:
    # Never accept literal credentials in stored MCP configuration.
    forbidden = {"token", "api_key", "password", "authorization", "secret"}

    def inspect(value: Any) -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                if key.casefold() in forbidden:
                    raise ValueError("MCP credentials must use environment secret references")
                inspect(child)
        elif isinstance(value, list):
            for child in value:
                inspect(child)

    inspect(config)
    return config


def _clean_schema(value: Any, depth: int = 0) -> Any:
    if depth > 6:
        raise ValueError("MCP schema exceeds the allowed nesting depth")
    if isinstance(value, dict):
        cleaned = {}
        for key in (
            "type",
            "properties",
            "required",
            "items",
            "enum",
            "minimum",
            "maximum",
            "minLength",
            "maxLength",
            "minItems",
            "maxItems",
            "additionalProperties",
        ):
            if key in value:
                item = value[key]
                if key == "properties" and isinstance(item, dict):
                    if len(item) > 100:
                        raise ValueError("MCP schema has too many properties")
                    cleaned[key] = {
                        str(name)[:100]: _clean_schema(rule, depth + 1)
                        for name, rule in item.items()
                    }
                elif key in {"items"}:
                    cleaned[key] = _clean_schema(item, depth + 1)
                elif key == "required" and isinstance(item, list):
                    cleaned[key] = [str(name)[:100] for name in item[:100]]
                elif key == "enum" and isinstance(item, list):
                    cleaned[key] = item[:100]
                elif key != "additionalProperties" or isinstance(item, bool):
                    cleaned[key] = item
        return cleaned
    if isinstance(value, list):
        return [_clean_schema(item, depth + 1) for item in value[:100]]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    raise ValueError("MCP schema contains an unsupported value")


@asynccontextmanager
async def _session(server: Any):
    try:
        from mcp import ClientSession
        from mcp.client.sse import sse_client
        from mcp.client.stdio import StdioServerParameters, stdio_client
        from mcp.client.streamable_http import streamable_http_client
    except ImportError as exc:
        raise RuntimeError("MCP SDK is not installed") from exc

    config = _safe_config(dict(server.config or {}))
    transport = server.transport
    if transport == "stdio":
        command = config.get("command")
        allowed = {
            value.strip()
            for value in os.getenv("MCP_ALLOWED_COMMANDS", "").split(",")
            if value.strip()
        }
        if not isinstance(command, str) or command not in allowed:
            raise PermissionError("MCP stdio command is not allowlisted")
        args = config.get("args", [])
        if not isinstance(args, list) or not all(
            isinstance(value, str) and len(value) <= 500 for value in args
        ):
            raise ValueError("Invalid MCP stdio arguments")
        cwd = config.get("cwd")
        if cwd:
            root = Path(os.getenv("HR_DATA_DIR", "./data")).resolve()
            working = Path(cwd).resolve()
            try:
                working.relative_to(root)
            except ValueError as exc:
                raise PermissionError(
                    "MCP working directory is outside the configured data root"
                ) from exc
        env_refs = config.get("env_secret_refs", {})
        if not isinstance(env_refs, dict) or len(env_refs) > 20:
            raise ValueError("Invalid MCP environment references")
        env = {"PATH": os.environ.get("PATH", "")}
        if os.getenv("SYSTEMROOT"):
            env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
        for key, ref in env_refs.items():
            if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", key):
                raise ValueError("Invalid MCP environment key")
            value = _secret(ref)
            if value is None:
                raise PermissionError("MCP credential environment reference is not configured")
            env[key] = value
        params = StdioServerParameters(command=command, args=args, env=env or None, cwd=cwd)
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield session
        return

    if transport not in {"streamable_http", "sse"}:
        raise ValueError("Unsupported MCP transport")
    url = config.get("url")
    parsed = urlsplit(url or "")
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
    ):
        raise ValueError("Invalid MCP server URL")
    if parsed.scheme == "http" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        try:
            if not ipaddress.ip_address(parsed.hostname).is_private:
                raise ValueError(
                    "Plain HTTP MCP endpoints must be loopback or private network addresses"
                )
        except ValueError as exc:
            raise ValueError(
                "Plain HTTP MCP endpoints must be loopback or private network addresses"
            ) from exc
    secret_ref = (config.get("auth") or {}).get("secret_ref")
    secret = _secret(secret_ref)
    if secret_ref and not secret:
        raise PermissionError("MCP credential environment reference is not configured")
    headers = {"Authorization": f"Bearer {secret}"} if secret else {}
    if transport == "streamable_http":
        async with httpx.AsyncClient(headers=headers) as http_client:
            async with streamable_http_client(url, http_client=http_client) as streams:
                read, write = streams[0], streams[1]
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    yield session
        return

    async with sse_client(url, headers=headers) as streams:
        read, write = streams[0], streams[1]
        async with ClientSession(read, write) as session:
            await session.initialize()
            yield session


async def discover(server: Any) -> list[dict[str, Any]]:
    async with asyncio.timeout(30):
        async with _session(server) as session:
            result = await session.list_tools()
    discovered = []
    for tool in result.tools:
        schema = _clean_schema(tool.inputSchema or {"type": "object", "properties": {}})
        if len(str(schema)) > 32_000:
            raise ValueError("MCP input schema is too large")
        discovered.append(
            {
                "name": tool.name,
                "description": (tool.description or "")[:1000],
                "input_schema": schema,
                "read_only": bool(
                    (tool.annotations or {}).get("readOnlyHint", False)
                    if isinstance(tool.annotations, dict)
                    else getattr(tool.annotations, "readOnlyHint", False)
                ),
            }
        )
    return discovered


async def call_tool(
    server: Any, remote_name: str, arguments: dict[str, Any], max_chars: int = 8000
) -> str:
    async with asyncio.timeout(30):
        async with _session(server) as session:
            result = await session.call_tool(remote_name, arguments)
    fragments = []
    for item in getattr(result, "content", []):
        text = getattr(item, "text", None)
        if isinstance(text, str):
            fragments.append(text)
    return "\n".join(fragments)[:max_chars]
