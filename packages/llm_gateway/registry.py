import os
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Protocol, runtime_checkable
from urllib.parse import quote

import yaml  # type: ignore[import-untyped]
from dotenv import load_dotenv

from packages.llm_gateway.base import LLMProvider
from packages.llm_gateway.embeddings.azure_openai import AzureOpenAIEmbeddingProvider
from packages.llm_gateway.embeddings.local_sentence_transformers import (
    LocalSentenceTransformerEmbeddingProvider,
)
from packages.llm_gateway.providers.anthropic import AnthropicProvider
from packages.llm_gateway.providers.fake import FakeProvider
from packages.llm_gateway.providers.openai_compat import OpenAICompatProvider
from packages.llm_gateway.types import ChatRequest, ChatResponse, ProviderUnavailable


@runtime_checkable
class _StreamingProvider(Protocol):
    async def chat_stream(
        self,
        req: ChatRequest,
        *,
        on_text_delta: Callable[[str], Awaitable[None]] | None = None,
    ) -> ChatResponse: ...


def _azure_v1_base(endpoint: str) -> str | None:
    base = endpoint.rstrip("/")
    for suffix in ("/responses", "/embeddings", "/chat/completions"):
        if base.endswith(suffix):
            candidate = base[: -len(suffix)]
            if candidate.endswith("/openai/v1"):
                return candidate
    if base.endswith("/openai/v1"):
        return base
    return None


class LLMGateway:
    def __init__(
        self,
        config_file: str = "config/llm.yaml",
        *,
        sensitive_data_local_only: bool = True,
        profile_overrides_loader: Callable[[], Awaitable[dict[str, dict[str, Any]]]] | None = None,
    ) -> None:
        load_dotenv(override=False)
        self.config_file = Path(config_file)
        self.sensitive_data_local_only = sensitive_data_local_only
        self.profile_overrides_loader = profile_overrides_loader
        self._mtime: int | None = None
        self._profiles: dict[str, dict[str, Any]] = {}

    def _embedding_provider(
        self, config: dict[str, Any]
    ) -> AzureOpenAIEmbeddingProvider | LocalSentenceTransformerEmbeddingProvider:
        provider = config.get("provider")
        if provider == "sentence_transformers":
            return LocalSentenceTransformerEmbeddingProvider(
                model=str(config.get("model", "BAAI/bge-m3")),
                dimensions=int(config.get("dimensions", 1024)),
                batch_size=int(config.get("batch_size", 32)),
                cache_folder=config.get("cache_folder"),
            )
        if provider != "azure_openai":
            raise ProviderUnavailable(f"Unsupported embedding provider: {provider}")
        endpoint = config.get("endpoint") or os.getenv(config.get("endpoint_env", "AZURE_OPENAI_ENDPOINT"), "")
        api_key = config.get("api_key") or os.getenv(config.get("api_key_env", "AZURE_OPENAI_API_KEY"), "")
        deployment = os.getenv(
            config.get("deployment_env", "AZURE_EMBEDDING_DEPLOYMENT"), ""
        ) or config.get("deployment", "")
        if not endpoint or not api_key or not deployment:
            raise ProviderUnavailable("Azure OpenAI embedding settings are incomplete")
        return AzureOpenAIEmbeddingProvider(
            endpoint=_azure_v1_base(endpoint) or endpoint.rstrip("/"),
            deployment=deployment,
            api_key=api_key,
            dimensions=int(config.get("dimensions", 1536)),
            batch_size=int(config.get("batch_size", 64)),
            timeout_s=int(config.get("timeout_s", 60)),
        )

    def _load(self) -> dict[str, dict[str, Any]]:
        try:
            mtime = self.config_file.stat().st_mtime_ns
        except OSError as exc:
            raise ProviderUnavailable(
                f"LLM config file is not readable: {self.config_file}"
            ) from exc
        if self._mtime != mtime:
            raw = yaml.safe_load(self.config_file.read_text(encoding="utf-8")) or {}
            profiles = raw.get("profiles", {})
            if not isinstance(profiles, dict):
                raise ValueError("LLM config 'profiles' must be a mapping")
            self._profiles = profiles
            self._mtime = mtime
        return self._profiles

    async def _load_runtime_profiles(self) -> dict[str, dict[str, Any]]:
        profiles = {name: dict(config) for name, config in self._load().items()}
        if self.profile_overrides_loader is not None:
            for name, override in (await self.profile_overrides_loader()).items():
                if name in profiles:
                    profiles[name].update(override)
        return profiles

    @staticmethod
    def _is_local(config: dict[str, Any]) -> bool:
        return config.get("data_policy") == "local_only"

    def _provider(self, config: dict[str, Any]) -> LLMProvider:
        provider = config.get("provider")
        model_env = config.get("model_env")
        raw_model = (
            (os.getenv(model_env, "") if model_env else "")
            or config.get("model")
            or os.getenv("LLM_MODEL", "")
        )
        model = str(raw_model or "")
        if provider == "fake":
            return FakeProvider(model=model or "fake")
        if provider == "openai_compat":
            key_env = config.get("api_key_env")
            if config.get("azure_deployment", False):
                endpoint = os.getenv(config.get("endpoint_env", "AZURE_OPENAI_ENDPOINT"), "")
                if not endpoint:
                    raise ProviderUnavailable("Azure OpenAI endpoint is not configured")
                v1_base = _azure_v1_base(endpoint)
                if v1_base:
                    # Azure v1 uses the deployment name in `model` at the shared endpoint.
                    base_url = v1_base
                    query_params = {}
                else:
                    base_url = f"{endpoint.rstrip('/')}/openai/deployments/{quote(model, safe='')}"
                    query_params = {
                        "api-version": os.getenv(
                            config.get("api_version_env", "AZURE_OPENAI_API_VERSION"),
                            config.get("api_version", "2025-04-01-preview"),
                        )
                    }
            else:
                base_url_env = config.get("base_url_env")
                base_url = (
                    (os.getenv(base_url_env, "") if base_url_env else "") or config["base_url"]
                )
                query_params = config.get("query_params", {})
            return OpenAICompatProvider(
                base_url=base_url,
                model=model,
                api_key=(config.get("api_key") or (os.getenv(key_env) if key_env else None)),
                context_tokens=int(config.get("context_tokens", 32768)),
                api_key_header=config.get("api_key_header", "Authorization"),
                api_key_prefix=config.get("api_key_prefix", "Bearer "),
                query_params=query_params,
                max_tokens_param=config.get("max_tokens_param", "max_tokens"),
                temperature_param=config.get("temperature_param", "temperature"),
            )
        if provider == "anthropic":
            key_env = config.get("api_key_env") or "ANTHROPIC_API_KEY"
            key = config.get("api_key") or os.getenv(key_env, "")
            if not key:
                raise ProviderUnavailable("Anthropic API key is not configured")
            return AnthropicProvider(
                model=model,
                api_key=key,
                base_url=config.get("base_url", "https://api.anthropic.com"),
            )
        raise ValueError(f"Unsupported LLM provider: {provider}")

    async def _call_with_fallback(
        self,
        profile: str,
        request: ChatRequest,
        invoke: Callable[[LLMProvider], Awaitable[ChatResponse]],
    ) -> ChatResponse:
        profiles = await self._load_runtime_profiles()
        if profile not in profiles:
            raise ProviderUnavailable(f"LLM profile is not configured: {profile}")
        config = profiles[profile]
        if (
            request.sensitivity == "high"
            and self.sensitive_data_local_only
            and not self._is_local(config)
        ):
            candidates = [item for item in profiles.values() if self._is_local(item)]
            if not candidates:
                raise ProviderUnavailable(
                    "Dữ liệu nhạy cảm bị chặn: chưa cấu hình LLM chạy cục bộ."
                )
            config = candidates[0]
        request.timeout_s = min(request.timeout_s, int(config.get("timeout_s", request.timeout_s)))
        try:
            return await invoke(self._provider(config))
        except (ProviderUnavailable, TimeoutError):
            for fallback_name in config.get("fallback", []):
                fallback = profiles.get(fallback_name)
                if not fallback or (self._is_local(config) and not self._is_local(fallback)):
                    continue
                if (
                    request.sensitivity == "high"
                    and self.sensitive_data_local_only
                    and not self._is_local(fallback)
                ):
                    continue
                return await invoke(self._provider(fallback))
            raise

    async def chat(self, profile: str, request: ChatRequest) -> ChatResponse:
        return await self._call_with_fallback(
            profile, request, lambda provider: provider.chat(request)
        )

    async def chat_stream(
        self,
        profile: str,
        request: ChatRequest,
        *,
        on_text_delta: Callable[[str], Awaitable[None]] | None = None,
    ) -> ChatResponse:
        async def _invoke(provider: LLMProvider) -> ChatResponse:
            if isinstance(provider, _StreamingProvider):
                return await provider.chat_stream(request, on_text_delta=on_text_delta)
            response = await provider.chat(request)
            if on_text_delta is not None:
                for block in response.content:
                    if block.type == "text" and block.text:
                        await on_text_delta(block.text)
            return response

        return await self._call_with_fallback(profile, request, _invoke)

    async def embed(self, texts: list[str], *, sensitivity: str = "normal") -> list[list[float]]:
        profiles = await self._load_runtime_profiles()
        config = profiles.get("embedding")
        if config is None:
            raise ProviderUnavailable("LLM embedding profile is not configured")
        if sensitivity == "high" and self.sensitive_data_local_only and not self._is_local(config):
            raise ProviderUnavailable(
                "Dữ liệu nhạy cảm bị chặn: embedding cục bộ chưa được cấu hình."
            )
        return await self._embedding_provider(config).embed(texts)
