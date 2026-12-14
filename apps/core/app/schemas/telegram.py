from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class TelegramLinkCodeResponse(BaseModel):
    code: str
    expires_at: datetime


class TelegramLinkRequest(BaseModel):
    code: str = Field(pattern=r"^[A-HJ-NP-Z2-9]{8}$")
    telegram_user_id: int = Field(gt=0, le=9_223_372_036_854_775_807)


class TelegramLinkResponse(BaseModel):
    linked: bool
    message: str


class TelegramIdentityRequest(BaseModel):
    bot: Literal["employee", "executive"]
    platform: Literal["telegram", "discord"] = "telegram"
    telegram_user_id: int | None = Field(default=None, gt=0, le=9_223_372_036_854_775_807)
    discord_user_id: int | None = Field(default=None, gt=0, le=9_223_372_036_854_775_807)

    @model_validator(mode="after")
    def require_platform_user_id(self) -> "TelegramIdentityRequest":
        platform_id = (
            self.telegram_user_id if self.platform == "telegram" else self.discord_user_id
        )
        if platform_id is None:
            raise ValueError(f"{self.platform}_user_id is required")
        return self


class TelegramIdentityResponse(BaseModel):
    authorized: bool
    reason: Literal["authorized", "unlinked", "inactive", "wrong_bot"]


class DiscordLinkRequest(BaseModel):
    code: str = Field(pattern=r"^[A-HJ-NP-Z2-9]{8}$")
    discord_user_id: int = Field(gt=0, le=9_223_372_036_854_775_807)
