"""Synthesize a Timbre voice preview from the API without loading Pipecat."""

import httpx

from ...preview import post_for_audio, register_preview, resolve_preview_sample_rate
from .config import GnaniTTSConfig


@register_preview("gnani")
async def synthesize(cfg: GnaniTTSConfig, text: str, client: httpx.AsyncClient) -> bytes:
    """Return mono WAV audio for the selected voice and language."""
    response = await post_for_audio(
        client,
        "Gnani AI",
        "https://api.vachana.ai/api/v1/tts/inference",
        headers={"X-API-Key-ID": cfg.api_key},
        json={
            "text": text,
            "model": cfg.model,
            "voice": cfg.voice,
            "language": cfg.language,
            "speed": cfg.speed,
            "audio_config": {"container": "wav", "sample_rate": resolve_preview_sample_rate(cfg)},
        },
    )
    return response.content
