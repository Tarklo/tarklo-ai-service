"""Build the text model for a role from settings.

TEXT_PROVIDER / TEXT_MODEL apply to every role; MODEL_<ROLE>=provider:model (e.g.
MODEL_MARKING=anthropic:claude-opus-5-5) overrides one role.
"""

import logging

from google.adk.models.anthropic_llm import AnthropicLlm
from google.adk.models.base_llm import BaseLlm
from google.adk.models.google_llm import Gemini
from google.adk.models.lite_llm import LiteLlm
from google.genai import types

from app.config import Settings, get_settings
from app.providers.fake import FakeLlm
from app.providers.specs import KEY_FIELDS, ModelSpec, ProviderError, parse_spec

log = logging.getLogger(__name__)

# Every role that asks for a text model. Role names are the agent names.
ROLES: tuple[str, ...] = (
    # Standalone agents
    "variants",
    "splitter",
    "marking",
    "extractor",
    "doubt_reply",
    "doubt_groups",
    "report_narrator",
    "notes",
    "mistakes",
    "attendance",
    # Zuro (text chat)
    "zuro",
    # Practice-set builder
    "practice_planner",
    "practice_generator",
    "practice_verifier",
    "practice_reviewer",
    # Pilo tutor
    "pilo_intake",
    "pilo_tutor",
    "pilo_guard",
    "pilo_escalation",
)

# Roles that call tools, and roles that read images or PDFs.
TOOL_ROLES = {"zuro", "variants", "practice_generator", "practice_verifier"}
VISION_ROLES = {"extractor", "pilo_intake"}


# A rate limit (429) or a hiccup (5xx) waits and tries again instead of failing the reply: the
# free AI Studio tier allows 15 requests a minute per model, and one practice set makes 5 to 9.
# 2 s doubling to 30 s across 6 attempts covers the minute the quota resets in.
GEMINI_RETRY = types.HttpRetryOptions(
    attempts=6,
    initial_delay=2.0,
    max_delay=30.0,
    exp_base=2.0,
    http_status_codes=[429, 500, 502, 503, 504],
)


def spec_for(role: str, settings: Settings | None = None) -> ModelSpec:
    if role not in ROLES:
        raise ProviderError(f"unknown model role {role!r}")
    settings = settings or get_settings()
    return parse_spec(settings.model_overrides.get(role, settings.text_default))


def gemini_client_kwargs(backend: str, settings: Settings) -> dict:
    """google.genai.Client options for one Gemini backend."""
    if backend == "vertex":
        if not settings.google_cloud_project:
            raise ProviderError("GOOGLE_CLOUD_PROJECT is required for the vertex backend")
        return {
            "enterprise": True,
            "project": settings.google_cloud_project,
            "location": settings.google_cloud_location,
        }
    if not settings.google_api_key:
        raise ProviderError("GOOGLE_API_KEY is required for Gemini on the studio backend")
    return {"api_key": settings.google_api_key}


def build_model(spec: ModelSpec, settings: Settings, role: str = "*") -> BaseLlm:
    match spec.provider:
        case "gemini":
            kwargs = gemini_client_kwargs(settings.text_gemini_backend, settings)
            return Gemini(model=spec.model, client_kwargs=kwargs, retry_options=GEMINI_RETRY)
        case "anthropic":
            from anthropic import AsyncAnthropic

            key = _key(spec, settings)
            return AnthropicLlm(model=spec.model, client=AsyncAnthropic(api_key=key))
        case "openai":
            return LiteLlm(model=f"openai/{spec.model}", api_key=_key(spec, settings))
        case "sarvam":
            return LiteLlm(
                model=f"sarvam/{spec.model}",
                api_key=_key(spec, settings),
                api_base=sarvam_api_base(spec.model),
            )
        case "fake":
            return FakeLlm(model=spec.model, role=role)
    raise ProviderError(f"unsupported provider {spec.provider!r}")


# Sarvam serves its own models on /v1 and the open-weight ones it hosts (glm5.3, gemma4, …)
# on /v2. The installed LiteLLM always uses /v1, so the base URL is chosen here.
SARVAM_V1_MODELS = {"sarvam-105b", "sarvam-105b-conversations"}


def sarvam_api_base(model: str) -> str:
    version = "v1" if model in SARVAM_V1_MODELS else "v2"
    return f"https://api.sarvam.ai/{version}"


def text_model(role: str, settings: Settings | None = None) -> BaseLlm:
    """The model an agent for `role` should use."""
    settings = settings or get_settings()
    return build_model(spec_for(role, settings), settings, role)


def _key(spec: ModelSpec, settings: Settings) -> str:
    field = KEY_FIELDS[spec.provider]
    key = getattr(settings, field)
    if not key:
        raise ProviderError(f"{field.upper()} is required for {spec}")
    return key


def validate_providers(settings: Settings | None = None) -> list[str]:
    """Check every role's model at startup.

    Returns problems found. Outside development a missing key or bad spec raises instead.
    Capability gaps (a tool role on Sarvam, a vision role on a text-only model) only warn.
    """
    settings = settings or get_settings()
    by_problem: dict[str, list[str]] = {}
    for role in ROLES:
        try:
            spec = spec_for(role, settings)
            build_model(spec, settings, role)
        except ProviderError as e:
            by_problem.setdefault(str(e), []).append(role)
            continue
        caps = spec.capabilities
        if role in TOOL_ROLES and not caps.tools:
            log.warning("role %s uses %s, whose tool calling is not verified", role, spec)
        if role in VISION_ROLES and not caps.vision:
            log.warning("role %s uses %s, which can't read images or PDFs", role, spec)
    for role in sorted(set(settings.model_overrides) - set(ROLES)):
        log.warning("MODEL_%s is set but %r is not a model role; it is ignored", role.upper(), role)
    problems = [f"{msg} (roles: {', '.join(roles)})" for msg, roles in by_problem.items()]
    if problems and not settings.is_development:
        raise ProviderError("; ".join(problems))
    for p in problems:
        log.warning("model setup: %s", p)
    return problems
