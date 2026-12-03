"""Gemma 4 26B A4B LLM configuration."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from ...base import BaseLLMConfig, BaseLLMSettings
from .catalog import DEFAULT_LLM_MODEL, LLM_MODELS


class Gemma4LLMSettings(BaseLLMSettings):
    """Standard LLM sampling knobs."""


class Gemma4LLMConfig(Gemma4LLMSettings, BaseLLMConfig):
    """Self-hosted Gemma 4 26B A4B via the model-server LLM slot. No API key."""

    name: str = "Gemma 4 26B A4B"

    provider: Literal["gemma4"] = "gemma4"
    model: str = Field(
        default=DEFAULT_LLM_MODEL,
        description="Model id as reported by GET /v1/models; must match the slot's served name.",
        json_schema_extra={"examples": list(LLM_MODELS)},
    )
