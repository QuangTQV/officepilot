from functools import lru_cache

from pydantic import SecretStr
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


@lru_cache
def get_settings() -> Settings:
    return Settings()
