"""Parse "provider:model" strings and describe what each provider can do."""

from dataclasses import dataclass

PROVIDERS = ("gemini", "anthropic", "openai", "sarvam", "fake")


class ProviderError(ValueError):
    """A model spec or provider setting is wrong, or its key is missing."""


@dataclass(frozen=True)
class Capabilities:
    tools: bool
    vision: bool
    # False means ADK falls back to an injected set_model_response tool for output_schema.
    native_schema: bool


CAPABILITIES: dict[str, Capabilities] = {
    "gemini": Capabilities(tools=True, vision=True, native_schema=True),
    "anthropic": Capabilities(tools=True, vision=True, native_schema=False),
    "openai": Capabilities(tools=True, vision=True, native_schema=True),
    # Sarvam's tool calling and JSON output are not verified for agent work yet.
    "sarvam": Capabilities(tools=False, vision=False, native_schema=False),
    "fake": Capabilities(tools=True, vision=True, native_schema=True),
}

# Settings field holding each provider's key; gemini depends on the backend, fake needs none.
KEY_FIELDS: dict[str, str] = {
    "anthropic": "anthropic_api_key",
    "openai": "openai_api_key",
    "sarvam": "sarvam_api_key",
}


@dataclass(frozen=True)
class ModelSpec:
    provider: str
    model: str

    @property
    def capabilities(self) -> Capabilities:
        return CAPABILITIES[self.provider]

    def __str__(self) -> str:
        return f"{self.provider}:{self.model}"


def parse_spec(value: str) -> ModelSpec:
    """'anthropic:claude-opus-5-5' -> ModelSpec('anthropic', 'claude-opus-5-5')."""
    provider, sep, model = value.strip().partition(":")
    provider = provider.strip().lower()
    model = model.strip()
    if not sep or not model:
        raise ProviderError(f"model spec {value!r} must look like 'provider:model'")
    if provider not in PROVIDERS:
        raise ProviderError(f"unknown provider {provider!r} in {value!r}; use one of {PROVIDERS}")
    return ModelSpec(provider, model)
