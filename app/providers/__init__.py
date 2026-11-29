"""Model providers.

Text models can be Gemini, Anthropic, OpenAI or Sarvam per role. Live is Gemini only.
"""

from app.providers.live import live_model
from app.providers.specs import ModelSpec, ProviderError, parse_spec
from app.providers.text import ROLES, spec_for, text_model, validate_providers

__all__ = [
    "ROLES",
    "ModelSpec",
    "ProviderError",
    "live_model",
    "parse_spec",
    "spec_for",
    "text_model",
    "validate_providers",
]
