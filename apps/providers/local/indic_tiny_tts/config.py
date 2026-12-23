"""Indic Tiny TTS configuration."""

from __future__ import annotations

from typing import ClassVar, Literal

from pydantic import Field

from ...base import BaseTTSConfig, BaseTTSSettings
from ...capabilities import languages_map, model_ids, settings_tree
from ...languages import language_schema_extra
from .catalog import DEFAULT_TTS_VOICE, TTS_CAPABILITIES, TTS_VOICES

_TTS_MODELS = model_ids(TTS_CAPABILITIES)


class IndicTinyTTSSettings(BaseTTSSettings):
    voice: str = Field(
        default=DEFAULT_TTS_VOICE,
        description="Indic Tiny TTS voice id (female or male).",
        json_schema_extra={"examples": list(TTS_VOICES)},
    )


class IndicTinyTTSConfig(IndicTinyTTSSettings, BaseTTSConfig):
    """Self-hosted Indic Tiny TTS Tamil via the model-server OpenAI speech API (CPU)."""

    settings_by_model_language: ClassVar[dict] = settings_tree(TTS_CAPABILITIES)

    name: str = "Indic Tiny TTS"

    provider: Literal["indic_tiny_tts"] = "indic_tiny_tts"
    model: str = Field(
        default=_TTS_MODELS[0],
        description="Model id as reported by GET /v1/models.",
        json_schema_extra={"examples": list(_TTS_MODELS)},
    )
    language: str = Field(
        default="ta",
        description="Canonical language id; sent on every request.",
        json_schema_extra=language_schema_extra(languages_map(TTS_CAPABILITIES)),
    )
