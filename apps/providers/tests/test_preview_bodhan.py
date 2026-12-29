"""Contract test for the Bodhan TTS preview adapter."""

from __future__ import annotations

import json

import httpx
import pytest

from apps.providers.adapters.bodhan.config import BodhanTTSConfig
from apps.providers.adapters.bodhan.preview import synthesize
from apps.providers.preview import PreviewProviderError
from apps.providers.tests.preview_harness import FAKE_WAV, json_body, run_adapter


def test_bodhan_sends_indicspeak_request_with_tts_key():
    cfg = BodhanTTSConfig(
        stt_api_key="stt-key",
        tts_api_key="tts-key",
        voice="amit",
        language="hi",
        style="storyteller",
        pace="moderate",
    )

    audio, request = run_adapter(
        synthesize, cfg, httpx.Response(200, content=FAKE_WAV), "Namaste"
    )

    assert audio == FAKE_WAV
    assert str(request.url) == "https://api.bodhan.ai/v1/audio/speech"
    assert request.headers["Authorization"] == "Bearer tts-key"
    body = json_body(request)
    assert body["model"] == "IndicSpeak-v2"
    assert body["voice"] == "amit"
    assert body["input"] == "Namaste"
    assert json.loads(body["instructions"]) == {
        "language": "hi",
        "style": "storyteller",
        "pace": "moderate",
    }


def test_bodhan_preview_requires_tts_key():
    cfg = BodhanTTSConfig(stt_api_key="stt-key", tts_api_key="", voice="amit")
    with pytest.raises(PreviewProviderError, match="tts_api_key"):
        run_adapter(synthesize, cfg, httpx.Response(200, content=FAKE_WAV), "Namaste")


def test_bodhan_preview_maps_http_error():
    cfg = BodhanTTSConfig(tts_api_key="tts-key", voice="amit")
    with pytest.raises(PreviewProviderError, match="Bodhan preview failed: 401"):
        run_adapter(synthesize, cfg, httpx.Response(401), "Namaste")
