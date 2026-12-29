"""Build Pipecat STT and TTS services from Bodhan configs."""

from __future__ import annotations

from ...registry import register_stt, register_tts
from .catalog import resolve_wire_language
from .config import BodhanSTTConfig, BodhanTTSConfig


def _require_key(value: str, name: str) -> str:
    key = (value or "").strip()
    if not key:
        raise ValueError(f"Bodhan requires {name}")
    return key


@register_stt
def create_stt(cfg: BodhanSTTConfig):
    from .stt import BodhanSTTService

    language = resolve_wire_language(cfg.model, cfg.language, kind="stt")
    return BodhanSTTService(
        api_key=_require_key(cfg.stt_api_key, "stt_api_key"),
        language=language,
        model=cfg.model,
        lookahead_ms=cfg.lookahead_ms,
    )


@register_tts
def create_tts(cfg: BodhanTTSConfig):
    from .tts import BodhanTTSService

    language = resolve_wire_language(cfg.model, cfg.language, kind="tts")
    return BodhanTTSService(
        api_key=_require_key(cfg.tts_api_key, "tts_api_key"),
        voice=cfg.voice,
        model=cfg.model,
        language=language,
        style=cfg.style,
        pace=cfg.pace,
    )
