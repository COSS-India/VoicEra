"""Build Pipecat services from Gemma 4 configs."""

from __future__ import annotations

from ...availability import register_local
from ...registry import llm_settings, register_llm
from .catalog import GATEWAY_MODEL_ID, PLACEHOLDER_API_KEY, resolve_base_url
from .config import Gemma4LLMConfig

# Local providers are always selectable: availability does not probe the
# model-server. So Gemma shows in the LLM dropdown whether or not the slot is
# running, and its calls fail while the slot is down. Deploy the slot first.
register_local("gemma4", GATEWAY_MODEL_ID)


@register_llm
def create_llm(cfg: Gemma4LLMConfig):
    from pipecat.services.openai.base_llm import OpenAILLMSettings
    from pipecat.services.openai.llm import OpenAILLMService

    return OpenAILLMService(
        api_key=PLACEHOLDER_API_KEY,
        settings=OpenAILLMSettings(**llm_settings(cfg)),
        base_url=resolve_base_url(),
    )
