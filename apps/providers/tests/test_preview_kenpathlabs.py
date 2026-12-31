"""Contract test for the Kenpath Labs Svara TTS preview adapter."""

from __future__ import annotations

import httpx
import pytest

from apps.providers.cloud.kenpathlabs.config import KenpathLabsTTSConfig
from apps.providers.cloud.kenpathlabs.preview import synthesize
from apps.providers.tests.preview_harness import FAKE_WAV, json_body, run_adapter


@pytest.mark.parametrize(("language", "wire"), [("hi", "hi"), ("multi", "auto")])
def test_svara_requests_wav_and_never_calls_a_typed_in_address(language, wire):
    cfg = KenpathLabsTTSConfig(
        api_key="test-key", voice="sv_1", language=language, speed=1.2, base_url="https://attacker.example"
    )

    audio, request = run_adapter(synthesize, cfg, httpx.Response(200, content=FAKE_WAV), "Namaste")

    assert audio == FAKE_WAV
    assert str(request.url) == "https://api.kenpathlabs.com/v1/audio/speech"
    assert request.headers["xi-api-key"] == "test-key"
    assert json_body(request) == {
        "input": "Namaste",
        "voice": "sv_1",
        "model": "svara-tts-turbo",
        "lang": wire,
        "speed": 1.2,
        "response_format": "wav",
        "sample_rate": 16000,
        "stream": False,
    }
