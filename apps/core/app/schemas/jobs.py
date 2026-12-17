import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

Platform = Literal["telegram", "discord"]
Bot = Literal["employee", "executive"]
JobStatus = Literal[
    "queued",
    "running",
    "awaiting_confirmation",
    "succeeded",
    "failed",
    "cancelled",
]


class GatewayIdentityPayload(BaseModel):
    platform: Platform
    bot: Bot
    telegram_user_id: int | None = Field(default=None, gt=0, le=9_223_372_036_854_775_807)
    discord_user_id: int | None = Field(default=None, gt=0, le=9_223_372_036_854_775_807)

    @model_validator(mode="after")
    def require_platform_user_id(self) -> "GatewayIdentityPayload":
        if self.platform_user_id is None:
            raise ValueError(f"{self.platform}_user_id is required")
        return self

    @property
    def platform_user_id(self) -> int | None:
        return self.telegram_user_id if self.platform == "telegram" else self.discord_user_id


class GatewayJobCreate(GatewayIdentityPayload):
    chat_id: int = Field(gt=0, le=9_223_372_036_854_775_807)
    message_id: int = Field(gt=0, le=9_223_372_036_854_775_807)
    request_text: str = Field(min_length=1, max_length=8000)
    attachments: list[dict[str, Any]] = Field(default_factory=list, max_length=10)

    @field_validator("request_text")
    @classmethod
    def require_nonblank_request(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("request_text cannot be blank")
        return value


class GatewayJobStatusRequest(GatewayIdentityPayload):
    recent_limit: int = Field(default=5, ge=1, le=20)


class GatewayJobCancelRequest(GatewayIdentityPayload):
    pass


class GatewayJobFeedbackRequest(GatewayIdentityPayload):
    job_id: uuid.UUID
    rating: Literal["up", "down"]


class GatewayJobFeedbackResponse(BaseModel):
    recorded: bool


class JobSummary(BaseModel):
    id: uuid.UUID
    status: JobStatus
    bot: Bot
    enqueued_at: datetime
    queue_position: int | None


class GatewayJobCreateResponse(BaseModel):
    id: uuid.UUID
    status: JobStatus
    queue_position: int | None
    queued_for_user: int
    duplicate: bool = False


class GatewayJobStatusResponse(BaseModel):
    running: JobSummary | None
    queued: list[JobSummary]
    recent: list[JobSummary]


class GatewayJobCancelResponse(BaseModel):
    cancelled: bool
    status: JobStatus | None
    stop_requested: bool = False
