"""Direct (non-Pipecat) TTS preview for self-hosted Maya 2 Native."""

from __future__ import annotations

import httpx

from ...preview import register_preview
from .._speech_preview import synthesize_speech
from .catalog import SAMPLE_RATE, resolve_base_url, resolve_wire_language
from .config import Maya2NativeTTSConfig


@register_preview("maya2_native")
async def synthesize(cfg: Maya2NativeTTSConfig, text: str, client: httpx.AsyncClient) -> bytes:
    """Return WAV bytes for ``text``; raise :class:`PreviewProviderError` on any server failure."""
    return await synthesize_speech(
        client,
        "Maya 2 Native",
        resolve_base_url,
        sample_rate=SAMPLE_RATE,
        text=text,
        model=cfg.model,
        voice=cfg.voice,
        language=resolve_wire_language(cfg.language),
    )
