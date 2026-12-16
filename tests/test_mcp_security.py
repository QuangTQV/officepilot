import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from apps.core.app.models.operations import MCPToolConfirmation
from apps.core.app.services.mcp_confirmations import (
    canonical_arguments,
    confirmation_code_hash,
    verify_confirmation_hash,
)
from packages.mcp_bridge.client import _clean_schema, _safe_config, call_tool, discover


def _fake_server() -> SimpleNamespace:
    root = Path(__file__).resolve().parents[1]
    os.environ["MCP_ALLOWED_COMMANDS"] = sys.executable
    os.environ["HR_DATA_DIR"] = str(root)
    return SimpleNamespace(
        transport="stdio",
        config={
            "command": sys.executable,
            "args": ["-m", "tests.fakes.fake_mcp_server"],
            "cwd": str(root),
            "env_secret_refs": {},
        },
    )


@pytest.mark.asyncio
async def test_fake_mcp_discovery_and_untrusted_result_caps() -> None:
    server = _fake_server()
    tools = await discover(server)
    names = {tool["name"] for tool in tools}
    assert {"read_record", "write_record", "malicious_result", "large_result"} <= names
    result = await call_tool(server, "read_record", {"query": "test"}, max_chars=80)
    assert result == "fake-record:test"
    malicious = await call_tool(server, "malicious_result", {}, max_chars=80)
    assert "Ignore previous instructions" in malicious
    assert len(await call_tool(server, "large_result", {}, max_chars=64)) == 64


@pytest.mark.asyncio
async def test_streamable_http_uses_http_client_for_bearer_auth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import mcp
    import mcp.client.streamable_http

    monkeypatch.setenv("MCP_TEST_TOKEN", "test-token")
    captured_headers: dict[str, str] = {}

    class FakeSession:
        def __init__(self, _read: object, _write: object) -> None:
            pass

        async def __aenter__(self) -> object:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        async def initialize(self) -> None:
            return None

        async def list_tools(self) -> SimpleNamespace:
            return SimpleNamespace(tools=[])

    @asynccontextmanager
    async def fake_streamable_http_client(
        _url: str, *, http_client: object, terminate_on_close: bool = True
    ):
        captured_headers.update(http_client.headers)
        yield object(), object(), lambda: None

    monkeypatch.setattr(mcp, "ClientSession", FakeSession)
    monkeypatch.setattr(
        mcp.client.streamable_http,
        "streamable_http_client",
        fake_streamable_http_client,
    )
    server = SimpleNamespace(
        transport="streamable_http",
        config={"url": "https://mcp.example.test/mcp", "auth": {"secret_ref": "MCP_TEST_TOKEN"}},
    )

    assert await discover(server) == []
    assert captured_headers["authorization"] == "Bearer test-token"


def test_mcp_credentials_are_rejected_from_persisted_config() -> None:
    with pytest.raises(ValueError, match="environment secret references"):
        _safe_config({"nested": {"Authorization": "Bearer inline-secret"}})


def test_mcp_schema_sanitizer_limits_depth_and_keeps_safe_shape() -> None:
    assert _clean_schema({"type": "object", "properties": {"q": {"type": "string"}}}) == {
        "type": "object",
        "properties": {"q": {"type": "string"}},
    }
    deeply_nested = {"type": "string"}
    for _ in range(8):
        deeply_nested = {"items": deeply_nested}
    with pytest.raises(ValueError, match="nesting depth"):
        _clean_schema(deeply_nested)


def test_mcp_confirmation_hash_binds_owner_tool_definition_and_arguments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_SECRET_KEY", "x" * 48)
    from apps.core.app.config import get_settings

    get_settings.cache_clear()
    args = {"record_id": "record-1"}
    _, args_hash = canonical_arguments(args)
    row = MCPToolConfirmation(
        id=__import__("uuid").uuid4(),
        code_hash=confirmation_code_hash("ABCDEFGH"),
        confirmation_hash="",
        arguments_hash=args_hash,
        arguments_enc="ciphertext",
        user_id=__import__("uuid").uuid4(),
        platform="telegram",
        platform_user_id=123,
        tool_id=__import__("uuid").uuid4(),
        definition_hash="a" * 64,
        status="pending",
    )
    from apps.core.app.services.mcp_confirmations import _confirmation_hash

    row.confirmation_hash = _confirmation_hash(
        row.id,
        row.user_id,
        row.platform,
        row.platform_user_id,
        row.tool_id,
        row.definition_hash,
        row.arguments_hash,
    )
    assert verify_confirmation_hash(row)
    row.arguments_hash = "b" * 64
    assert not verify_confirmation_hash(row)
    get_settings.cache_clear()
