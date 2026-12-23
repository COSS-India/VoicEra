"""Build Pipecat TTS service from Indic Tiny TTS config."""

from __future__ import annotations

from ...availability import register_local
from ...registry import register_tts
from .catalog import GATEWAY_MODEL_ID, SAMPLE_RATE, resolve_base_url
from .config import IndicTinyTTSConfig

register_local("indic_tiny_tts", GATEWAY_MODEL_ID)


@register_tts
def create_tts(cfg: IndicTinyTTSConfig):
    from .tts import IndicTinyTTSService

    return IndicTinyTTSService(
        api_key="not-needed",
        base_url=resolve_base_url(),
        model=cfg.model,
        voice=cfg.voice,
        language=cfg.language,
        sample_rate=SAMPLE_RATE,
    )
