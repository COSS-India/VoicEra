"""Bodhan hosted STT + TTS configuration."""

from __future__ import annotations

from typing import ClassVar, Literal

from pydantic import BaseModel, Field, field_validator

from ...base import BaseSTTConfig, BaseTTSConfig, BaseTTSSettings
from ...capabilities import languages_map, model_ids, settings_tree
from ...languages import language_schema_extra
from .catalog import (
    DEFAULT_LOOKAHEAD_MS,
    DEFAULT_TTS_PACE,
    DEFAULT_TTS_STYLE,
    DEFAULT_TTS_VOICE,
    LOOKAHEAD_MS_OPTIONS,
    STT_CAPABILITIES,
    TTS_CAPABILITIES,
    TTS_PACES,
    TTS_STYLES,
)

_STT_MODELS = model_ids(STT_CAPABILITIES)
_TTS_MODELS = model_ids(TTS_CAPABILITIES)


class BodhanAuth(BaseModel):
    stt_api_key: str = Field(
        default="",
        description=(
            "Bodhan Virtual Key created for indic-transcribe-realtime. "
            "Keys are per model; this key cannot call IndicSpeak-v2."
        ),
        json_schema_extra={"secret": True},
    )
    tts_api_key: str = Field(
        default="",
        description=(
            "Bodhan Virtual Key created for IndicSpeak-v2. "
            "Keys are per model; this key cannot call indic-transcribe-realtime."
        ),
        json_schema_extra={"secret": True},
    )


class BodhanSTTSettings(BaseModel):
    lookahead_ms: int = Field(
        default=DEFAULT_LOOKAHEAD_MS,
        description=(
            "Milliseconds to wait after each word before committing. "
            "Live default is 320 (fastest engine)."
        ),
        json_schema_extra={"examples": list(LOOKAHEAD_MS_OPTIONS)},
    )

    @field_validator("lookahead_ms")
    @classmethod
    def _check_lookahead_ms(cls, value: int) -> int:
        if value not in LOOKAHEAD_MS_OPTIONS:
            allowed = ", ".join(str(item) for item in LOOKAHEAD_MS_OPTIONS)
            raise ValueError(f"lookahead_ms must be one of {allowed}")
        return value


class BodhanTTSSettings(BaseTTSSettings):
    voice: str = Field(
        default=DEFAULT_TTS_VOICE,
        description="IndicSpeak-v2 voice name. Available voices depend on language.",
    )
    style: str = Field(
        default=DEFAULT_TTS_STYLE,
        description="Speaking style sent inside IndicSpeak-v2 instructions JSON.",
        json_schema_extra={"examples": list(TTS_STYLES)},
    )
    pace: str = Field(
        default=DEFAULT_TTS_PACE,
        description="Speaking pace sent inside IndicSpeak-v2 instructions JSON.",
        json_schema_extra={"examples": list(TTS_PACES)},
    )


class BodhanSTTConfig(BodhanAuth, BodhanSTTSettings, BaseSTTConfig):
    """Bodhan Indic-Transcribe Realtime configuration."""

    settings_by_model_language: ClassVar[dict] = settings_tree(STT_CAPABILITIES)

    name: str = "Bodhan"

    provider: Literal["bodhan"] = "bodhan"
    model: str = Field(
        default=_STT_MODELS[0],
        description="Bodhan streaming speech-to-text model.",
        json_schema_extra={"examples": list(_STT_MODELS)},
    )
    language: str = Field(
        default="hi",
        description="Canonical language id for transcription (required; no auto-detect).",
        json_schema_extra=language_schema_extra(languages_map(STT_CAPABILITIES)),
    )


class BodhanTTSConfig(BodhanAuth, BodhanTTSSettings, BaseTTSConfig):
    """Bodhan IndicSpeak-v2 text-to-speech configuration."""

    settings_by_model_language: ClassVar[dict] = settings_tree(TTS_CAPABILITIES)

    name: str = "Bodhan"

    provider: Literal["bodhan"] = "bodhan"
    model: str = Field(
        default=_TTS_MODELS[0],
        description="Bodhan text-to-speech model.",
        json_schema_extra={"examples": list(_TTS_MODELS)},
    )
    language: str = Field(
        default="hi",
        description="Canonical language id for synthesis.",
        json_schema_extra=language_schema_extra(languages_map(TTS_CAPABILITIES)),
    )
