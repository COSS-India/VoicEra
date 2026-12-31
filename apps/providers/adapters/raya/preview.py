"""Direct (non-Pipecat) TTS preview for Raya Bakbak."""

from __future__ import annotations

import base64
import json

import httpx
import numpy as np

from ...preview import PreviewProviderError, pcm_to_wav, post_for_audio, register_preview
from .catalog import resolve_tts_base_url, resolve_voice_id, resolve_wire_language
from .config import RayaTTSConfig

# Fixed on purpose: ``cfg.base_url`` comes from the request, and the API must not
# send a key to an address a user typed in.
_ENDPOINT = f"{resolve_tts_base_url()}/v1/text-to-speech/stream"


def _float_pcm(stream: str) -> bytes:
    """Join the float32 audio chunks of a Raya event stream."""
    chunks, event = [], "message"
    for line in stream.splitlines():
        field, _, value = line.partition(":")
        if field == "event":
            event = value.strip()
        elif field == "data" and value.strip():
            message = json.loads(value)
            if (message.get("type") or event) == "chunk":
                chunks.append(base64.b64decode(message.get("data") or ""))
    return b"".join(chunks)


@register_preview("raya")
async def synthesize(cfg: RayaTTSConfig, text: str, client: httpx.AsyncClient) -> bytes:
    """Return WAV bytes for ``text``; raise :class:`PreviewProviderError` on any vendor failure."""
    language = resolve_wire_language(cfg.model, cfg.language, kind="tts")
    payload = {
        "text": text,
        "voice_id": resolve_voice_id(cfg.model, language, cfg.voice),
        "model": cfg.model,
        "language": language,
        "sample_rate": cfg.sample_rate,
        "speed": cfg.speed,
    }
    headers = {"X-API-Key": cfg.api_key.strip(), "Accept": "text/event-stream"}
    response = await post_for_audio(client, "Raya", _ENDPOINT, json=payload, headers=headers)
    float_pcm = _float_pcm(response.text)
    if not float_pcm:
        raise PreviewProviderError("Raya preview returned no audio")
    samples = np.frombuffer(float_pcm, dtype=np.float32)
    pcm = (np.clip(samples, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()
    return pcm_to_wav(pcm, sample_rate=cfg.sample_rate)
