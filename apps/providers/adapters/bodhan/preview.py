"""Direct (non-Pipecat) TTS preview for Bodhan IndicSpeak-v2."""

from __future__ import annotations

import httpx

from ...preview import PreviewProviderError, post_for_audio, register_preview
from .catalog import TTS_ENDPOINT, resolve_wire_language, speech_payload
from .config import BodhanTTSConfig


@register_preview("bodhan")
async def synthesize(cfg: BodhanTTSConfig, text: str, client: httpx.AsyncClient) -> bytes:
    """Return WAV bytes for ``text``; raise :class:`PreviewProviderError` on any vendor failure."""
    key = (cfg.tts_api_key or "").strip()
    if not key:
        raise PreviewProviderError("Bodhan preview requires tts_api_key")

    language = resolve_wire_language(cfg.model, cfg.language, kind="tts")
    response = await post_for_audio(
        client,
        "Bodhan",
        TTS_ENDPOINT,
        json=speech_payload(
            text=text,
            model=cfg.model,
            voice=cfg.voice,
            language=language,
            style=cfg.style,
            pace=cfg.pace,
        ),
        headers={"Authorization": f"Bearer {key}"},
    )
    return response.content
