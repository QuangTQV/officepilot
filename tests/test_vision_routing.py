"""Turns with an image use the vision profile; the cloud only when a Superadmin allowed it."""

from typing import Any

import pytest

from apps.agent_runtime.loop import AgentConfig, run_agent_turn
from packages.llm_gateway import Block, ChatRequest, ChatResponse, ToolSpec
from packages.llm_gateway.types import image_mime

JPEG = b"\xff\xd8\xff\xe0" + b"0" * 20


class _RecordingLLM:
    def __init__(self) -> None:
        self.calls: list[tuple[str, ChatRequest]] = []

    async def chat_stream(self, profile: str, req: ChatRequest, on_text_delta=None):
        self.calls.append((profile, req))
        if len(self.calls) == 1:
            return ChatResponse(
                [
                    Block(
                        "tool_use", tool_use_id="t1", name="read_chat_file", input={"file_id": "x"}
                    )
                ],
                "tool_use",
            )
        return ChatResponse([Block("text", text="Ảnh là một bảng chấm công.")], "end_turn")


async def _run(config: AgentConfig) -> _RecordingLLM:
    llm = _RecordingLLM()

    async def execute(_name: str, _args: dict[str, Any]) -> dict[str, Any]:
        return {"image_attached": True, "_llm_images": [JPEG]}

    async def validate(_name: str, args: dict[str, Any]) -> dict[str, Any]:
        return args

    result = await run_agent_turn(
        llm, [ToolSpec("read_chat_file", "r", {})], "Đọc ảnh này", execute, validate, config=config
    )
    assert result.text == "Ảnh là một bảng chấm công."
    return llm


@pytest.mark.asyncio
async def test_images_stay_local_by_default():
    llm = await _run(AgentConfig(image_profile="vision"))
    (first_profile, first), (second_profile, second) = llm.calls
    assert first_profile == "agent_main" and not first.require_local
    assert second_profile == "vision"
    assert second.require_local and second.sensitivity == "high"


@pytest.mark.asyncio
async def test_superadmin_may_allow_images_to_the_cloud():
    llm = await _run(AgentConfig(image_profile="vision", images_allow_cloud=True))
    profile, request = llm.calls[1]
    assert profile == "vision"
    assert not request.require_local and request.sensitivity == "normal"
    # Turns without an image keep the normal (local-only) policy.
    assert llm.calls[0][1].sensitivity == "high"


@pytest.mark.asyncio
async def test_without_a_vision_profile_images_use_the_main_profile():
    llm = await _run(AgentConfig())
    assert llm.calls[1][0] == "agent_main"


def test_image_type_is_detected():
    assert image_mime(JPEG) == "image/jpeg"
    assert image_mime(b"\x89PNG\r\n\x1a\n") == "image/png"
    assert image_mime(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == "image/webp"
