"""Shared TTS preview call for model-server's OpenAI-compatible speech slot.

The one-shot counterpart of ``_openai_speech.py``: same endpoint and fields, but
free of pipecat, which the API must not load. Not a provider itself (see there).
"""

from __future__ import annotations

from collections.abc import Callable

import httpx

from ..preview import PreviewProviderError, pcm_to_wav, post_for_audio


async def synthesize_speech(
    client: httpx.AsyncClient,
    label: str,
    resolve_base_url: Callable[[], str],
    *,
    sample_rate: int,
    text: str,
    model: str,
    voice: str,
    **fields: str,
) -> bytes:
    """Return WAV bytes for ``text``. ``fields`` are the model's own extras
    (``instructions``, ``language``); empty ones are left out. ``sample_rate`` is
    used when the server doesn't name its rate."""
    try:
        base_url = resolve_base_url()
    except RuntimeError as exc:
        raise PreviewProviderError(f"{label} preview: MODEL_SERVER_URL is not set") from exc
    payload = {"input": text, "model": model, "voice": voice.strip(), "response_format": "pcm"}
    payload.update({name: value.strip() for name, value in fields.items() if value.strip()})
    response = await post_for_audio(client, label, f"{base_url.rstrip('/')}/audio/speech", json=payload)
    return pcm_to_wav(response.content, sample_rate=int(response.headers.get("x-sample-rate", sample_rate)))
