from __future__ import annotations

import pytest

from packages.llm_gateway import LLMGateway


@pytest.mark.asyncio
async def test_gateway_loads_profile_overrides_for_each_request(tmp_path) -> None:
    config = tmp_path / "llm.yaml"
    config.write_text(
        "profiles:\n  agent_main:\n    provider: openai_compat\n    model: qwen-base\n"
        "    base_url: http://127.0.0.1:8080/v1\n    data_policy: local_only\n",
        encoding="utf-8",
    )
    current = {"model": "qwen-first"}

    async def load_overrides():
        return {"agent_main": dict(current)}

    gateway = LLMGateway(str(config), profile_overrides_loader=load_overrides)

    assert (await gateway._load_runtime_profiles())["agent_main"]["model"] == "qwen-first"
    current["model"] = "qwen-second"
    assert (await gateway._load_runtime_profiles())["agent_main"]["model"] == "qwen-second"


@pytest.mark.asyncio
async def test_gateway_ignores_override_for_unknown_profile(tmp_path) -> None:
    config = tmp_path / "llm.yaml"
    config.write_text("profiles:\n  agent_main:\n    provider: fake\n", encoding="utf-8")

    async def load_overrides():
        return {"unknown": {"model": "must-not-be-added"}}

    profiles = await LLMGateway(
        str(config), profile_overrides_loader=load_overrides
    )._load_runtime_profiles()

    assert set(profiles) == {"agent_main"}
