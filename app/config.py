import os
from functools import lru_cache
from typing import Literal

from dotenv import dotenv_values
from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

GeminiBackend = Literal["studio", "vertex"]
# "fake" is the offline scripted model for tests and `make dev-offline`.
TextProvider = Literal["gemini", "anthropic", "openai", "sarvam", "fake"]

# Default text model per provider, used when TEXT_MODEL is empty.
TEXT_MODEL_DEFAULTS: dict[str, str] = {
    "gemini": "gemini-3.8-flash",
    "anthropic": "claude-opus-5-5",
    "sarvam": "sarvam-105b-conversations",
    "fake": "echo",
}

# Default Live model per backend (Gemini 3.8 Live has the same name on both).
LIVE_MODEL_DEFAULTS: dict[str, str] = {
    "studio": "gemini-3.8-live",
    "vertex": "gemini-3.8-live",
}


class Settings(BaseSettings):
    """Read from the environment, or from .env in development."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # --- Service ---
    env: str = "development"
    log_level: str = "info"
    # Shared secret tarklo-server sends in X-Internal-Token. Empty disables the check,
    # which is only allowed when env is "development".
    internal_token: str = ""
    # Where tools reach tarklo-server's public API, with the signed-in user's token.
    tarklo_server_url: str = "http://localhost:8080"
    server_timeout_s: float = 20.0

    # --- Text models: TEXT_PROVIDER (+ TEXT_MODEL) for every role; MODEL_<ROLE> overrides one ---
    text_provider: TextProvider = "gemini"
    # Empty picks TEXT_MODEL_DEFAULTS[text_provider]; OpenAI has no default, so set it.
    text_model: str = ""
    model_overrides: dict[str, str] = Field(default_factory=dict)

    # --- Provider keys ---
    google_api_key: str = ""
    anthropic_api_key: str = ""
    openai_api_key: str = ""
    sarvam_api_key: str = ""

    # --- Gemini backends: text and Live can differ ---
    # e.g. text on the AI Studio key while Live runs on Vertex AI for the demo.
    text_gemini_backend: GeminiBackend = "studio"
    live_backend: GeminiBackend = "studio"
    google_cloud_project: str = ""
    # Live models are not served from "global".
    google_cloud_location: str = "us-central1"

    # --- Live voice: always Gemini Live (the only provider with a live audio model) ---
    live_model: str = ""
    live_voice: str = "Kore"
    # Empty lets the model follow the speaker (Hindi, Hinglish, English).
    live_language: str = ""

    # --- Limits ---
    marking_concurrency: int = 4
    request_timeout_s: float = 120.0

    @model_validator(mode="after")
    def _collect_overrides(self) -> "Settings":
        """Gather MODEL_<ROLE>=provider:model from the environment and .env."""
        found: dict[str, str] = {}
        env_file = self.model_config.get("env_file")
        from_file = dotenv_values(env_file) if env_file and os.path.exists(env_file) else {}
        sources = [from_file, os.environ]
        for source in sources:
            for key, value in source.items():
                if key.upper().startswith("MODEL_") and value:
                    found[key[len("MODEL_") :].lower()] = value
        self.model_overrides = {**found, **self.model_overrides}
        if not self.text_model:
            if self.text_provider not in TEXT_MODEL_DEFAULTS:
                raise ValueError(f"TEXT_MODEL is required for TEXT_PROVIDER={self.text_provider}")
            self.text_model = TEXT_MODEL_DEFAULTS[self.text_provider]
        if not self.live_model:
            self.live_model = LIVE_MODEL_DEFAULTS[self.live_backend]
        return self

    @property
    def text_default(self) -> str:
        """The "provider:model" every role uses unless MODEL_<ROLE> overrides it."""
        return f"{self.text_provider}:{self.text_model}"

    @property
    def is_development(self) -> bool:
        return self.env == "development"


@lru_cache
def get_settings() -> Settings:
    return Settings()
