"""Indic Tiny TTS — model-server OpenAI speech client with explicit ``language``."""

from __future__ import annotations

from typing import Any

from pipecat.services.settings import TTSSettings

from apps.providers.runtime_language import translate_delta_language

from .._openai_speech import ModelServerSpeechTTSService
from .catalog import DEFAULT_TTS_VOICE, SAMPLE_RATE, TTS_MODEL, resolve_wire_language


class IndicTinyTTSService(ModelServerSpeechTTSService):
    LABEL = "Indic Tiny TTS"
    NATIVE_SAMPLE_RATE = SAMPLE_RATE
    SENDS_STYLE = False
    VOICE_OPTIONAL = False

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str = TTS_MODEL,
        voice: str = DEFAULT_TTS_VOICE,
        language: str | None = "ta",
        sample_rate: int | None = None,
        **kwargs,
    ):
        super().__init__(
            api_key=api_key,
            base_url=base_url,
            model=model,
            voice=voice,
            sample_rate=sample_rate,
            **kwargs,
        )
        self._language = resolve_wire_language(language) if language else None

    async def _update_settings(self, delta: TTSSettings) -> dict[str, Any]:
        translate_delta_language(delta, resolve_wire_language)
        return await super()._update_settings(delta)

    def _request_params(self, text: str) -> dict:
        params = super()._request_params(text)
        if self._language:
            params["extra_body"] = {"language": self._language}
        return params
