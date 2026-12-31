"""Direct (non-Pipecat) TTS preview for Kenpath Labs Svara."""

from __future__ import annotations

import httpx

from ...preview import PREVIEW_SAMPLE_RATE_HZ, post_for_audio, register_preview, resolve_wire_language
from .catalog import DEFAULT_BASE_URL, TTS_CAPABILITIES
from .config import KenpathLabsTTSConfig

# Fixed on purpose: ``cfg.base_url`` comes from the request, and the API must not
# send a key to an address a user typed in.
_ENDPOINT = f"{DEFAULT_BASE_URL}/v1/audio/speech"


@register_preview("kenpathlabs")
async def synthesize(cfg: KenpathLabsTTSConfig, text: str, client: httpx.AsyncClient) -> bytes:
    """Return WAV bytes for ``text``; raise :class:`PreviewProviderError` on any vendor failure."""
    payload = {
        "input": text,
        "voice": cfg.voice,
        "model": cfg.model,
        "lang": resolve_wire_language(TTS_CAPABILITIES, cfg.model, cfg.language),
        "speed": cfg.speed,
        "response_format": "wav",
        "sample_rate": PREVIEW_SAMPLE_RATE_HZ,
        "stream": False,
    }
    response = await post_for_audio(client, "Svara", _ENDPOINT, json=payload, headers={"xi-api-key": cfg.api_key})
    return response.content
