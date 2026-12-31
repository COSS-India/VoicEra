"""Contract test for the LMNT TTS preview adapter."""

from __future__ import annotations

import httpx

from apps.providers.cloud.lmnt.config import LmntTTSConfig
from apps.providers.cloud.lmnt.preview import synthesize
from apps.providers.tests.preview_harness import json_body, run_adapter, wav_sample_rate


def test_lmnt_requests_16k_pcm():
    cfg = LmntTTSConfig(api_key="test-key", voice="leah", language="hi")

    audio, request = run_adapter(synthesize, cfg, httpx.Response(200, content=b"\x00\x01" * 8), "Namaste")

    assert wav_sample_rate(audio) == 16000
    assert str(request.url) == "https://api.lmnt.com/v1/ai/speech/bytes"
    assert request.headers["X-API-Key"] == "test-key"
    assert json_body(request) == {
        "text": "Namaste",
        "voice": "leah",
        "model": "aurora",
        "language": "hi",
        "format": "pcm_s16le",
        "sample_rate": 16000,
    }
