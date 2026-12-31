"""Contract tests for the Raya TTS preview adapter."""

from __future__ import annotations

import base64
import json
import wave
from io import BytesIO

import httpx
import numpy as np
import pytest

from apps.providers.adapters.raya.catalog import resolve_voice_id
from apps.providers.adapters.raya.config import RayaTTSConfig
from apps.providers.adapters.raya.preview import synthesize
from apps.providers.preview import PreviewProviderError
from apps.providers.tests.preview_harness import json_body, run_adapter


def _chunk(*samples: float) -> str:
    return base64.b64encode(np.array(samples, dtype=np.float32).tobytes()).decode()


def test_raya_joins_the_streamed_chunks_and_never_calls_a_typed_in_address():
    cfg = RayaTTSConfig(api_key="test-key", voice="Neha", sample_rate=16000, base_url="https://attacker.example")
    stream = (
        f"event: chunk\ndata: {json.dumps({'data': _chunk(0.0, 1.0)})}\n\n"
        f"data: {json.dumps({'type': 'chunk', 'data': _chunk(-2.0)})}\n\n"
        f"event: done\ndata: {json.dumps({'type': 'done', 'done': True})}\n\n"
    )

    audio, request = run_adapter(synthesize, cfg, httpx.Response(200, text=stream), "Namaste")

    with wave.open(BytesIO(audio), "rb") as wav:
        assert wav.getframerate() == 16000
        assert np.frombuffer(wav.readframes(3), dtype=np.int16).tolist() == [0, 32767, -32767]  # clipped
    assert str(request.url) == "https://hub.getraya.app/v1/text-to-speech/stream"
    assert request.headers["X-API-Key"] == "test-key"
    assert json_body(request) == {
        "text": "Namaste",
        "voice_id": resolve_voice_id("standard", "hi", "Neha"),
        "model": "standard",
        "language": "hi",
        "sample_rate": 16000,
        "speed": 1.0,
    }


def test_raya_stream_without_audio_raises_preview_error():
    stream = 'event: error\ndata: {"message": "quota"}\n\n'
    with pytest.raises(PreviewProviderError, match="no audio"):
        run_adapter(synthesize, RayaTTSConfig(api_key="k"), httpx.Response(200, text=stream))
