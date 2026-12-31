"""Direct (non-Pipecat) TTS preview for self-hosted Higgs TTS."""

from __future__ import annotations

import httpx

from ...preview import register_preview
from .._speech_preview import synthesize_speech
from .catalog import NO_STYLE, SAMPLE_RATE, resolve_base_url
from .config import HiggsTTSConfig


@register_preview("higgs_tts")
async def synthesize(cfg: HiggsTTSConfig, text: str, client: httpx.AsyncClient) -> bytes:
    """Return WAV bytes for ``text``; raise :class:`PreviewProviderError` on any server failure."""
    style = "" if cfg.style.strip().lower() == NO_STYLE else cfg.style
    return await synthesize_speech(
        client,
        "Higgs TTS",
        resolve_base_url,
        sample_rate=SAMPLE_RATE,
        text=text,
        model=cfg.model,
        voice=cfg.voice,
        instructions=style,
    )
