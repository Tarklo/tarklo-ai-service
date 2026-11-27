from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Read from the environment, or from .env in development."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    env: str = "development"
    log_level: str = "info"
    # Shared secret tarklo-server sends in X-Internal-Token. Empty disables the check,
    # which is only allowed when env is "development".
    internal_token: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
