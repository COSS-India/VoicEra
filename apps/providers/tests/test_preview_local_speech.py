"""Contract tests for the self-hosted TTS previews that share ``local/_speech_preview.py``."""

from __future__ import annotations

import httpx
import pytest

from apps.providers.local.higgs_tts import preview as higgs
from apps.providers.local.higgs_tts.config import HiggsTTSConfig
from apps.providers.local.indic_mio import preview as mio
from apps.providers.local.indic_mio.config import IndicMioTTSConfig
from apps.providers.local.indic_parler import preview as parler
from apps.providers.local.indic_parler.config import IndicParlerTTSConfig
from apps.providers.local.maya2_native import preview as maya
from apps.providers.local.maya2_native.config import Maya2NativeTTSConfig
from apps.providers.local.rumik_oss import preview as rumik
from apps.providers.local.rumik_oss.config import RumikOssTTSConfig
from apps.providers.preview import PreviewProviderError
from apps.providers.tests.preview_harness import json_body, run_adapter, wav_sample_rate

PCM = b"\x00\x01" * 8


@pytest.mark.parametrize(
    ("synthesize", "cfg", "rate", "extras"),
    [
        (maya.synthesize, Maya2NativeTTSConfig(voice="Ahana", language="mr"), 24000, {"language": "mr"}),
        (rumik.synthesize, RumikOssTTSConfig(voice="Ira", style="calm, slow"), 24000, {"instructions": "calm, slow"}),
        (parler.synthesize, IndicParlerTTSConfig(voice="", style="A clear voice."), 44100, {"instructions": "A clear voice."}),
        (mio.synthesize, IndicMioTTSConfig(voice="hi_f"), 44100, {}),
        (higgs.synthesize, HiggsTTSConfig(voice="hi_f", style="emotion:contentment"), 24000, {"instructions": "emotion:contentment"}),
        (higgs.synthesize, HiggsTTSConfig(voice="hi_f", style="none"), 24000, {}),  # "none" is the UI's word for no tags
    ],
)
def test_local_preview_sends_what_the_live_call_sends(monkeypatch, synthesize, cfg, rate, extras):
    monkeypatch.setenv("MODEL_SERVER_URL", "http://model-server:8000/v1/")

    audio, request = run_adapter(synthesize, cfg, httpx.Response(200, content=PCM), "Namaste")

    assert wav_sample_rate(audio) == rate
    assert str(request.url) == "http://model-server:8000/v1/audio/speech"
    assert json_body(request) == {
        "input": "Namaste",
        "model": cfg.model,
        "voice": cfg.voice,
        "response_format": "pcm",
        **extras,
    }


def test_local_preview_uses_the_rate_the_server_names(monkeypatch):
    monkeypatch.setenv("MODEL_SERVER_URL", "http://model-server:8000/v1")
    response = httpx.Response(200, content=PCM, headers={"X-Sample-Rate": "16000"})

    audio, _ = run_adapter(maya.synthesize, Maya2NativeTTSConfig(), response)

    assert wav_sample_rate(audio) == 16000


def test_local_preview_failures_become_preview_errors(monkeypatch):
    monkeypatch.setenv("MODEL_SERVER_URL", "http://model-server:8000/v1")
    with pytest.raises(PreviewProviderError, match="503"):
        run_adapter(maya.synthesize, Maya2NativeTTSConfig(), httpx.Response(503))

    monkeypatch.delenv("MODEL_SERVER_URL")
    with pytest.raises(PreviewProviderError, match="MODEL_SERVER_URL"):
        run_adapter(maya.synthesize, Maya2NativeTTSConfig(), httpx.Response(200, content=PCM))
