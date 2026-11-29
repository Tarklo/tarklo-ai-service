import pytest
from google.adk.models.anthropic_llm import AnthropicLlm
from google.adk.models.google_llm import Gemini
from google.adk.models.lite_llm import LiteLlm

from app.config import Settings
from app.providers import ProviderError, live_model, parse_spec, text_model, validate_providers
from app.providers.fake import FakeLlm
from app.providers.text import gemini_client_kwargs

KEYS = dict(google_api_key="g", anthropic_api_key="a", openai_api_key="o", sarvam_api_key="s")


def settings(**kw) -> Settings:
    return Settings(
        **{"text_provider": "gemini", "text_model": "gemini-flash-latest", **KEYS, **kw}
    )


def test_parse_spec():
    spec = parse_spec(" Anthropic : claude-opus-5-5 ")
    assert (spec.provider, spec.model) == ("anthropic", "claude-opus-5-5")
    for bad in ("claude-opus-5-5", "nope:model", "gemini:"):
        with pytest.raises(ProviderError):
            parse_spec(bad)


@pytest.mark.parametrize(
    ("spec", "cls", "model"),
    [
        ("gemini:gemini-flash-latest", Gemini, "gemini-flash-latest"),
        ("anthropic:claude-opus-5-5", AnthropicLlm, "claude-opus-5-5"),
        ("openai:gpt-test", LiteLlm, "openai/gpt-test"),
        ("sarvam:sarvam-105b", LiteLlm, "sarvam/sarvam-105b"),
        ("fake:x", FakeLlm, "x"),
    ],
)
def test_each_provider_builds_its_class(spec, cls, model):
    m = text_model("marking", settings(model_overrides={"marking": spec}))
    assert isinstance(m, cls)
    assert m.model == model


def test_role_override_beats_default():
    s = settings(model_overrides={"notes": "sarvam:sarvam-105b"})
    assert isinstance(text_model("variants", s), Gemini)
    assert isinstance(text_model("notes", s), LiteLlm)


def test_override_read_from_environment(monkeypatch):
    monkeypatch.setenv("MODEL_PILO_TUTOR", "anthropic:claude-opus-5-5")
    s = Settings(**KEYS)
    assert s.model_overrides["pilo_tutor"] == "anthropic:claude-opus-5-5"
    assert "default" not in s.model_overrides


def test_gemini_backends_are_separate():
    s = settings(text_gemini_backend="studio", live_backend="vertex", google_cloud_project="p")
    assert gemini_client_kwargs("studio", s) == {"api_key": "g"}
    assert gemini_client_kwargs("vertex", s) == {
        "enterprise": True,
        "project": "p",
        "location": "us-central1",
    }
    assert text_model("zuro", s).client_kwargs == {"api_key": "g"}
    live = live_model(s)
    assert live.client_kwargs["enterprise"] is True
    assert live.model == "gemini-3.8-live"


def test_live_model_defaults_and_voice():
    live = live_model(settings(live_voice="Puck", live_language="hi-IN"))
    assert live.model == "gemini-3.8-live"
    voice = live.speech_config.voice_config.prebuilt_voice_config.voice_name
    assert voice == "Puck"
    assert live.speech_config.language_code == "hi-IN"


def test_live_is_always_gemini():
    # There is no live provider setting: Live is fixed to Gemini.
    assert "live_provider" not in Settings.model_fields
    assert type(live_model(settings())).__name__ == "Gemini"


def test_sarvam_routes_hosted_models_to_v2():
    s = settings()
    assert text_model(
        "notes", Settings(**{**s.model_dump(), "model_overrides": {"notes": "sarvam:sarvam-105b"}})
    )
    from app.providers.text import sarvam_api_base

    assert sarvam_api_base("sarvam-105b") == "https://api.sarvam.ai/v1"
    assert sarvam_api_base("glm5.3") == "https://api.sarvam.ai/v2"


def test_text_provider_defaults(monkeypatch):
    monkeypatch.delenv("TEXT_MODEL", raising=False)
    assert Settings(text_provider="gemini").text_default == "gemini:gemini-3.8-flash"
    assert Settings(text_provider="anthropic").text_default == "anthropic:claude-opus-5-5"
    assert Settings(text_provider="sarvam").text_default == "sarvam:sarvam-105b-conversations"
    assert Settings(text_provider="openai", text_model="m").text_default == "openai:m"
    with pytest.raises(ValueError, match="TEXT_MODEL"):
        Settings(text_provider="openai")


def test_missing_key():
    s = Settings(text_provider="anthropic", text_model="claude-opus-5-5")
    with pytest.raises(ProviderError, match="ANTHROPIC_API_KEY"):
        text_model("notes", s)
    with pytest.raises(ProviderError, match="GOOGLE_CLOUD_PROJECT"):
        gemini_client_kwargs("vertex", Settings())


def test_validate_warns_in_development_and_raises_elsewhere():
    problems = validate_providers(
        Settings(env="development", text_provider="gemini", text_model="g")
    )
    assert len(problems) == 1 and "GOOGLE_API_KEY" in problems[0]
    with pytest.raises(ProviderError):
        validate_providers(Settings(env="production", text_provider="gemini", text_model="g"))
    assert validate_providers(settings(env="production")) == []
