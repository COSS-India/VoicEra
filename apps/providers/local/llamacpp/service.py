"""Build Pipecat LLM service for llama.cpp."""

from __future__ import annotations

from ...registry import register_llm, llm_settings
from .catalog import resolve_base_url
from .config import LlamaCppLLMConfig


@register_llm
def create_llm(cfg: LlamaCppLLMConfig):
    from pipecat.services.openai.base_llm import OpenAILLMSettings
    from pipecat.services.openai.llm import OpenAILLMService

    return OpenAILLMService(
        api_key="local",
        base_url=resolve_base_url(cfg.base_url),
        settings=OpenAILLMSettings(**llm_settings(cfg)),
    )