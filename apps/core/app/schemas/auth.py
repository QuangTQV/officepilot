from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=1, max_length=1024)


class LoginResponse(BaseModel):
    user_id: str
    username: str
    csrf_token: str
    expires_in: int


class CurrentUserResponse(BaseModel):
    id: str
    username: str
    role: str | None
    csrf_token: str
    # Permission code -> scope, so the Dashboard shows only what the user can use.
    permissions: dict[str, str] = Field(default_factory=dict)


class MessageResponse(BaseModel):
    message: str
