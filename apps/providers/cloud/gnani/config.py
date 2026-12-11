"""Gnani AI configuration shared by the API catalog and voice runtime."""

from __future__ import annotations

from typing import ClassVar, Literal

from pydantic import BaseModel, Field, ValidationInfo, field_validator

from ...base import BaseLLMConfig, BaseLLMSettings, BaseSTTConfig, BaseTTSConfig, BaseTTSSettings
from ...capabilities import languages_map, model_ids, settings_tree
from ...languages import language_schema_extra
from .catalog import (
    LLM_MODEL,
    SPEED_V3,
    SPEED_V25_MAX,
    SPEED_V25_MIN,
    STT_CAPABILITIES,
    TTS_CAPABILITIES,
    VOICES,
)


class GnaniAuth(BaseModel):
    api_key: str = Field(
        min_length=1, repr=False, description="Gnani API key.", json_schema_extra={"secret": True}
    )


def _wire_language(value: str, codes: dict[str, str]) -> str:
    for wire, canonical in codes.items():
        if value in (wire, canonical):
            return wire
    raise ValueError("Unsupported language for the selected Gnani model")


class GnaniSTTConfig(GnaniAuth, BaseSTTConfig):
    """Prisma real-time speech recognition."""

    settings_by_model_language: ClassVar[dict] = settings_tree(STT_CAPABILITIES)
    name: str = "Gnani AI"
    provider: Literal["gnani"] = "gnani"
    model: Literal["prisma-v3.0", "prisma-v2.5"] = Field(
        default=model_ids(STT_CAPABILITIES)[0],
        json_schema_extra={"examples": list(model_ids(STT_CAPABILITIES))},
    )
    language: str = Field(
        default="en",
        validate_default=True,
        description="Transcription language.",
        json_schema_extra=language_schema_extra(
            languages_map(STT_CAPABILITIES), allow_custom_input=False
        ),
    )

    @field_validator("language")
    @classmethod
    def validate_language(cls, value: str, info: ValidationInfo) -> str:
        model = info.data.get("model")
        return _wire_language(value, STT_CAPABILITIES[model]["languages"]) if model else value


class GnaniTTSSettings(BaseTTSSettings):
    voice: str = Field(
        default_factory=lambda data: VOICES[data["model"]][0],
        description="A voice from the selected Timbre model.",
    )
    speed: float = Field(default=1.0, description="Speech speed multiplier.")


class GnaniTTSConfig(GnaniAuth, GnaniTTSSettings, BaseTTSConfig):
    """Timbre streaming speech synthesis."""

    settings_by_model_language: ClassVar[dict] = settings_tree(TTS_CAPABILITIES)
    name: str = "Gnani AI"
    provider: Literal["gnani"] = "gnani"
    model: Literal["timbre-v3.0", "timbre-v2.5"] = Field(
        default=model_ids(TTS_CAPABILITIES)[0],
        json_schema_extra={"examples": list(model_ids(TTS_CAPABILITIES))},
    )
    language: str = Field(
        default="en",
        validate_default=True,
        description="Synthesis language.",
        json_schema_extra=language_schema_extra(
            languages_map(TTS_CAPABILITIES), allow_custom_input=False
        ),
    )

    @field_validator("language")
    @classmethod
    def validate_language(cls, value: str, info: ValidationInfo) -> str:
        model = info.data.get("model")
        return _wire_language(value, TTS_CAPABILITIES[model]["languages"]) if model else value

    @field_validator("voice")
    @classmethod
    def validate_voice(cls, value: str, info: ValidationInfo) -> str:
        model = info.data.get("model")
        if model and value not in VOICES[model]:
            raise ValueError(f"Voice is unavailable for {model}")
        return value

    @field_validator("speed")
    @classmethod
    def validate_speed(cls, value: float, info: ValidationInfo) -> float:
        model = info.data.get("model")
        if model == "timbre-v3.0" and value not in SPEED_V3:
            raise ValueError(f"Timbre v3.0 speeds are {SPEED_V3}")
        if model == "timbre-v2.5" and not SPEED_V25_MIN <= value <= SPEED_V25_MAX:
            raise ValueError(
                f"Timbre v2.5 speed must be between {SPEED_V25_MIN} and {SPEED_V25_MAX}"
            )
        return value


class GnaniLLMConfig(GnaniAuth, BaseLLMSettings, BaseLLMConfig):
    """Evon streaming chat completions and tool calling."""

    name: str = "Gnani AI"
    provider: Literal["gnani"] = "gnani"
    model: Literal["evon-v3.5"] = Field(
        default=LLM_MODEL, json_schema_extra={"examples": [LLM_MODEL]}
    )
