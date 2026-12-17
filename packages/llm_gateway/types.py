from dataclasses import dataclass, field
from typing import Any, Literal

BlockType = Literal["text", "image", "tool_use", "tool_result"]


@dataclass(slots=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass(slots=True)
class Block:
    type: BlockType
    text: str | None = None
    data: bytes | None = None
    tool_use_id: str | None = None
    name: str | None = None
    input: dict[str, Any] | None = None
    raw_arguments: str | None = None
    is_error: bool = False


@dataclass(slots=True)
class Message:
    role: Literal["system", "user", "assistant"]
    content: list[Block]


@dataclass(slots=True)
class ChatRequest:
    messages: list[Message]
    tools: list[ToolSpec] | None = None
    response_schema: dict[str, Any] | None = None
    temperature: float = 0.0
    max_tokens: int = 2048
    timeout_s: int = 60
    sensitivity: Literal["normal", "high"] = "normal"
    require_local: bool = False
    job_id: str | None = None


@dataclass(slots=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass(slots=True)
class ChatResponse:
    content: list[Block]
    stop_reason: str
    usage: Usage = field(default_factory=Usage)
    model: str = "unknown"


@dataclass(slots=True)
class Capabilities:
    tool_calling: bool = False
    parallel_tools: bool = False
    json_schema: bool = False
    vision: bool = False
    max_context_tokens: int = 0


@dataclass(slots=True)
class HealthStatus:
    healthy: bool
    detail: str = ""


class GatewayError(RuntimeError):
    pass


class ProviderUnavailable(GatewayError):
    pass


class AuthError(GatewayError):
    pass


class RateLimitError(GatewayError):
    pass


class ContextTooLongError(GatewayError):
    pass


class ContentRefusedError(GatewayError):
    pass


class StructuredOutputFailed(GatewayError):
    pass


def image_mime(data: bytes) -> str:
    """The image type from its first bytes; providers need it in data URLs."""
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    return "image/png"
