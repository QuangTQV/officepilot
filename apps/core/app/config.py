from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://hr_ai:change-me@127.0.0.1:5432/hr_ai"
    app_secret_key: SecretStr = SecretStr("")
    field_encryption_key: SecretStr = SecretStr("")
    llm_config_file: str = "config/llm.yaml"
    sensitive_data_local_only: bool = True
    llm_timeout_s: int = 60
    dashboard_cookie_secure: bool = False
    internal_token: SecretStr = SecretStr("")
    desktop_agent_url: str = "http://127.0.0.1:8765"
    desktop_agent_token: SecretStr = SecretStr("")
    assistant_name: str = "Em Thu Chi HR"
    telegram_exec_bot_token: SecretStr = SecretStr("")
    telegram_emp_bot_token: SecretStr = SecretStr("")
    discord_exec_bot_token: SecretStr = SecretStr("")
    discord_emp_bot_token: SecretStr = SecretStr("")
    discord_bot_token: SecretStr = SecretStr("")
    # Sending replies from the HR mailbox is off unless Superadmin turns it on.
    gmail_send_enabled: bool = False
    max_concurrent_jobs: int = Field(default=1, ge=1, le=20)


@lru_cache
def get_settings() -> Settings:
    return Settings()
