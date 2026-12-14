import pytest

from packages.llm_gateway.providers.fake import FakeProvider
from packages.llm_gateway.providers.openai_compat import OpenAICompatProvider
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


def test_azure_v1_responses_endpoint_is_normalized_for_chat_and_embeddings(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    endpoint = "https://resource.example/openai/v1/responses"
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", endpoint)
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT", "hr-chat")
    monkeypatch.setenv("AZURE_EMBEDDING_DEPLOYMENT", "hr-embedding")
    gateway = LLMGateway(str(tmp_path / "llm.yaml"))

    chat = gateway._provider(
        {
            "provider": "openai_compat",
            "azure_deployment": True,
            "endpoint_env": "AZURE_OPENAI_ENDPOINT",
            "api_key_env": "AZURE_OPENAI_API_KEY",
            "model_env": "AZURE_OPENAI_DEPLOYMENT",
            "api_version_env": "AZURE_OPENAI_API_VERSION",
        }
    )
    assert chat._url("chat/completions") == "https://resource.example/openai/v1/chat/completions"

    embedding = gateway._embedding_provider(
        {
            "provider": "azure_openai",
            "endpoint_env": "AZURE_OPENAI_ENDPOINT",
            "api_key_env": "AZURE_OPENAI_API_KEY",
            "deployment_env": "AZURE_EMBEDDING_DEPLOYMENT",
        }
    )
    assert embedding.endpoint == "https://resource.example/openai/v1"


def test_azure_resource_root_keeps_legacy_deployment_route(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://resource.example")
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT", "hr-chat")
    gateway = LLMGateway(str(tmp_path / "llm.yaml"))
    provider = gateway._provider(
        {
            "provider": "openai_compat",
            "azure_deployment": True,
            "endpoint_env": "AZURE_OPENAI_ENDPOINT",
            "api_key_env": "AZURE_OPENAI_API_KEY",
            "model_env": "AZURE_OPENAI_DEPLOYMENT",
            "api_version_env": "AZURE_OPENAI_API_VERSION",
            "api_version": "2025-04-01-preview",
        }
    )
    assert provider._url("chat/completions") == (
        "https://resource.example/openai/deployments/hr-chat/chat/completions"
        "?api-version=2025-04-01-preview"
    )


def test_gpt5_azure_payload_omits_unsupported_temperature() -> None:
    request = ChatRequest(messages=[], temperature=0.0, max_tokens=400)
    reasoning_provider = OpenAICompatProvider(
        base_url="https://resource.example/openai/v1", model="gpt-5.4-mini",
        api_key="test-key", api_key_header="api-key", api_key_prefix="",
        max_tokens_param="max_completion_tokens", temperature_param=None,
    )
    ordinary_provider = OpenAICompatProvider(
        base_url="https://resource.example/openai/v1", model="gpt-4.1-mini",
        api_key="test-key", api_key_header="api-key", api_key_prefix="",
    )

    assert "temperature" not in reasoning_provider._payload(request)
    assert ordinary_provider._payload(request)["temperature"] == 0.0
