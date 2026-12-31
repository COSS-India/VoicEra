"""Direct (non-Pipecat) TTS preview for self-hosted Rumik OSS."""

from __future__ import annotations

import httpx

from ...preview import register_preview
from .._speech_preview import synthesize_speech
from .catalog import SAMPLE_RATE, resolve_base_url
from .config import RumikOssTTSConfig


@register_preview("rumik_oss")
async def synthesize(cfg: RumikOssTTSConfig, text: str, client: httpx.AsyncClient) -> bytes:
    """Return WAV bytes for ``text``; raise :class:`PreviewProviderError` on any server failure."""
    return await synthesize_speech(
        client,
        "Rumik OSS",
        resolve_base_url,
        sample_rate=SAMPLE_RATE,
        text=text,
        model=cfg.model,
        voice=cfg.voice,
        instructions=cfg.style,
    )
