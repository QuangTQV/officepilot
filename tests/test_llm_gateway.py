import pytest

from packages.llm_gateway.providers.fake import FakeProvider
from packages.llm_gateway.registry import LLMGateway
from packages.llm_gateway.types import Block, ChatRequest, ChatResponse, ProviderUnavailable


@pytest.mark.asyncio
async def test_fake_provider_returns_scenario() -> None:
    expected = ChatResponse([Block(type="text", text="Xin chào")], "end_turn", model="fixture")
    provider = FakeProvider([expected])
    result = await provider.chat(ChatRequest(messages=[]))
    assert result.content[0].text == "Xin chào"
    assert len(provider.requests) == 1


@pytest.mark.asyncio
async def test_sensitive_request_cannot_fall_back_to_cloud(tmp_path) -> None:
    config = tmp_path / "llm.yaml"
    config.write_text(
        "profiles:\n  cloud:\n    provider: fake\n    data_policy: allow_cloud\n", encoding="utf-8"
    )
    gateway = LLMGateway(str(config), sensitive_data_local_only=True)
    with pytest.raises(ProviderUnavailable, match="(?i)dữ liệu nhạy cảm"):
        await gateway.chat("cloud", ChatRequest(messages=[], sensitivity="high"))


@pytest.mark.asyncio
async def test_sensitive_request_routes_to_local_profile(tmp_path) -> None:
    config = tmp_path / "llm.yaml"
    config.write_text(
        "profiles:\n  cloud:\n    provider: fake\n    model: cloud\n    data_policy: allow_cloud\n"
        "  local:\n    provider: fake\n    model: local\n    data_policy: local_only\n",
        encoding="utf-8",
    )
    gateway = LLMGateway(str(config), sensitive_data_local_only=True)
    result = await gateway.chat("cloud", ChatRequest(messages=[], sensitivity="high"))
    assert result.model == "local"
