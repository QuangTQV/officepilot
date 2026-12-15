import uuid
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from apps.core.app.schemas.jobs import Platform


class DocumentIngestRequest(BaseModel):
    platform: Platform
    telegram_user_id: int | None = Field(default=None, gt=0)
    discord_user_id: int | None = Field(default=None, gt=0)
    title: str = Field(min_length=1, max_length=300)
    document_no: str | None = Field(default=None, max_length=120)
    version: str | None = Field(default=None, max_length=80)
    source_name: str = Field(min_length=1, max_length=500)
    content: str = Field(min_length=1, max_length=1_000_000)
    effective_from: date | None = None
    effective_to: date | None = None
    access_level: Literal["public", "internal"] = "internal"

    @field_validator("content")
    @classmethod
    def trim_content(cls, value: str) -> str:
        return value.strip()

    @property
    def platform_user_id(self) -> int | None:
        return self.telegram_user_id if self.platform == "telegram" else self.discord_user_id


class DocumentSearchRequest(BaseModel):
    platform: Platform
    telegram_user_id: int | None = Field(default=None, gt=0)
    discord_user_id: int | None = Field(default=None, gt=0)
    query: str = Field(min_length=2, max_length=500)
    limit: int = Field(default=8, ge=1, le=20)

    @property
    def platform_user_id(self) -> int | None:
        return self.telegram_user_id if self.platform == "telegram" else self.discord_user_id


class DocumentSearchHit(BaseModel):
    document_id: uuid.UUID
    title: str
    document_no: str | None
    version: str | None
    source_name: str
    applies_to: str | None = None
    chunk: str
    score: float
