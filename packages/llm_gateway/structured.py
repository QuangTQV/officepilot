import json
import re

from pydantic import BaseModel, ValidationError

from packages.llm_gateway.registry import LLMGateway
from packages.llm_gateway.types import Block, ChatRequest, Message, StructuredOutputFailed


def _extract_json(text: str):
    candidate = text.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", candidate, re.S | re.I)
    return json.loads(fenced.group(1) if fenced else candidate)


async def structured(
    gateway: LLMGateway,
    *,
    profile: str,
    prompt: str,
    schema: type[BaseModel],
    sensitivity: str = "normal",
    max_repairs: int = 2,
) -> BaseModel:
    messages = [Message("user", [Block("text", text=prompt)])]
    for attempt in range(max_repairs + 1):
        response = await gateway.chat(
            profile,
            ChatRequest(
                messages, response_schema=schema.model_json_schema(), sensitivity=sensitivity
            ),
        )
        text = "\n".join(b.text or "" for b in response.content if b.type == "text")
        try:
            return schema.model_validate(_extract_json(text))
        except (json.JSONDecodeError, ValidationError, TypeError) as exc:
            if attempt == max_repairs:
                raise StructuredOutputFailed(
                    "Model did not return valid structured output"
                ) from exc
            messages.append(Message("assistant", [Block("text", text=text)]))
            messages.append(
                Message(
                    "user",
                    [
                        Block(
                            "text",
                            text=f"Sửa JSON theo schema. Lỗi: {type(exc).__name__}. Chỉ trả JSON.",
                        )
                    ],
                )
            )
    raise StructuredOutputFailed("Model did not return valid structured output")
