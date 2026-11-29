"""The Live (voice) model. Gemini Live is the only provider with a live, two-way audio model."""

from google.adk.models.google_llm import Gemini
from google.genai import types

from app.config import Settings, get_settings
from app.providers.text import gemini_client_kwargs


def live_model(settings: Settings | None = None) -> Gemini:
    settings = settings or get_settings()
    speech = types.SpeechConfig(
        voice_config=types.VoiceConfig(
            prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=settings.live_voice)
        ),
        language_code=settings.live_language or None,
    )
    return Gemini(
        model=settings.live_model,
        speech_config=speech,
        client_kwargs=gemini_client_kwargs(settings.live_backend, settings),
    )
