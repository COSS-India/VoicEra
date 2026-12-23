"""llama.cpp LLM configuration."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from ...base import BaseLLMConfig, BaseLLMSettings
from .catalog import DEFAULT_LLM_MODEL, LLM_MODELS


class LlamaCppLLMSettings(BaseLLMSettings):
    """Sampling knobs; host comes from ``base_url`` or ``LLAMACPP_BASE_URL``."""

    base_url: str | None = Field(
        default=None,
        description="OpenAI-compatible base URL (e.g. http://host.docker.internal:8080/v1).",
    )


class LlamaCppLLMConfig(LlamaCppLLMSettings, BaseLLMConfig):
    """Chat LLM via a local llama.cpp server."""

    name: str = "llama.cpp"

    provider: Literal["llamacpp"] = "llamacpp"
    model: str = Field(
        default=DEFAULT_LLM_MODEL,
        description="Model name exposed by the llama-server ``--alias`` (or path basename).",
        json_schema_extra={
            "examples": list(LLM_MODELS),
            "allow_custom_input": True,
        },
    )