"""Direct (non-Pipecat) TTS preview for LMNT."""

from __future__ import annotations

import httpx

from ...preview import PREVIEW_SAMPLE_RATE_HZ, pcm_to_wav, post_for_audio, register_preview
from .config import LmntTTSConfig

_ENDPOINT = "https://api.lmnt.com/v1/ai/speech/bytes"


@register_preview("lmnt")
async def synthesize(cfg: LmntTTSConfig, text: str, client: httpx.AsyncClient) -> bytes:
    """Return WAV bytes for ``text``; raise :class:`PreviewProviderError` on any vendor failure."""
    payload = {
        "text": text,
        "voice": cfg.voice,
        "model": cfg.model,
        "language": cfg.language,
        "format": "pcm_s16le",
        "sample_rate": PREVIEW_SAMPLE_RATE_HZ,
    }
    response = await post_for_audio(client, "LMNT", _ENDPOINT, json=payload, headers={"X-API-Key": cfg.api_key})
    return pcm_to_wav(response.content, sample_rate=PREVIEW_SAMPLE_RATE_HZ)
