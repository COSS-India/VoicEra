"""Build Gnani services for a VoicEra call."""

from ...registry import llm_settings, register_llm, register_stt, register_tts
from .catalog import LLM_BASE_URL
from .config import GnaniLLMConfig, GnaniSTTConfig, GnaniTTSConfig


@register_stt
def create_stt(cfg: GnaniSTTConfig):
    from pipecat_gnani import GnaniSTTService

    return GnaniSTTService(
        api_key=cfg.api_key,
        settings=GnaniSTTService.Settings(model=cfg.model, language=cfg.language),
    )


@register_tts
def create_tts(cfg: GnaniTTSConfig):
    from pipecat_gnani import GnaniTTSService

    return GnaniTTSService(
        api_key=cfg.api_key,
        settings=GnaniTTSService.Settings(
            model=cfg.model,
            language=cfg.language,
            voice=cfg.voice,
            speed=cfg.speed,
        ),
    )


@register_llm
def create_llm(cfg: GnaniLLMConfig):
    from pipecat.services.openai.llm import OpenAILLMService

    from .llm import evon_headers

    return OpenAILLMService(
        api_key=cfg.api_key,
        base_url=LLM_BASE_URL,
        default_headers=evon_headers(cfg.api_key),
        settings=OpenAILLMService.Settings(**llm_settings(cfg), extra={"reasoning_effort": "none"}),
    )
