"""Tests for the direct TTS preview registry and shared helpers."""

from __future__ import annotations

import wave
from io import BytesIO
from unittest.mock import patch

import httpx
import pytest
from pydantic import BaseModel

from apps.providers.base import Kind
from apps.providers.preview import (
    PREVIEW_ADAPTERS,
    PREVIEW_SAMPLE_RATE_HZ,
    PreviewProviderError,
    has_preview_adapter,
    import_vendor_previews,
    pcm_to_wav,
    post_for_audio,
    register_preview,
    resolve_preview_sample_rate,
    resolve_wire_language,
    synthesize_preview,
)


class _DummyConfig(BaseModel):
    provider: str = "dummy"


class _DummyConfigWithSampleRate(BaseModel):
    provider: str = "dummy"
    sample_rate: int = 24000


def test_register_preview_adds_to_registry():
    # Arrange: patch.dict restores the shared registry even if the assert fails.
    with patch.dict(PREVIEW_ADAPTERS):
        # Act
        @register_preview("dummy-test-provider")
        async def synth(cfg, text, client):
            return b"audio"

        # Assert
        assert has_preview_adapter("dummy-test-provider")
    assert not has_preview_adapter("dummy-test-provider")


def test_synthesize_preview_dispatches_to_registered_adapter(monkeypatch):
    # Arrange
    async def fake_adapter(cfg, text, client):
        assert text == "hello"
        return b"wav-bytes"

    monkeypatch.setitem(PREVIEW_ADAPTERS, "dummy-test-provider", fake_adapter)

    async def run():
        async with httpx.AsyncClient() as client:
            return await synthesize_preview("dummy-test-provider", _DummyConfig(), "hello", client)

    # Act
    result = _run(run())

    # Assert
    assert result == b"wav-bytes"


def test_synthesize_preview_raises_for_unknown_provider():
    # Arrange
    async def run():
        async with httpx.AsyncClient() as client:
            await synthesize_preview("no-such-provider", _DummyConfig(), "hello", client)

    # Act / Assert
    with pytest.raises(PreviewProviderError, match="No preview adapter"):
        _run(run())


def test_pcm_to_wav_wraps_pcm_with_correct_header():
    # Arrange
    pcm = b"\x00\x01" * 8000  # 8000 frames of s16 mono

    # Act
    wav_bytes = pcm_to_wav(pcm, sample_rate=16000)

    # Assert
    with wave.open(BytesIO(wav_bytes), "rb") as wf:
        assert wf.getframerate() == 16000
        assert wf.getnchannels() == 1
        assert wf.getsampwidth() == 2
        assert wf.getnframes() == 8000


def test_resolve_preview_sample_rate_falls_back_to_shared_default():
    assert resolve_preview_sample_rate(_DummyConfig()) == PREVIEW_SAMPLE_RATE_HZ


def test_resolve_preview_sample_rate_prefers_configs_own_field():
    # Mirrors smallest/service.py using cfg.sample_rate for the live call
    # instead of a fixed constant — preview must respect the same choice.
    assert resolve_preview_sample_rate(_DummyConfigWithSampleRate()) == 24000


def test_resolve_preview_sample_rate_respects_explicit_zero():
    # A falsy-but-set 0 must not be mistaken for "field absent".
    assert resolve_preview_sample_rate(_DummyConfigWithSampleRate(sample_rate=0)) == 0


def test_import_vendor_previews_registers_sarvam_without_raising():
    # Act
    import_vendor_previews()

    # Assert
    assert has_preview_adapter("sarvam")


def test_every_tts_provider_has_a_preview():
    from apps.providers.registry import TTS_CONFIGS, load_providers

    load_providers()
    import_vendor_previews()

    assert set(TTS_CONFIGS) - set(PREVIEW_ADAPTERS) == set()


def test_import_vendor_previews_logs_and_continues_on_broken_vendor_module():
    # Arrange: the vendor package resolves, but its preview.py itself is broken
    # (e.g. a bad import inside it) — a ModuleNotFoundError whose .name is NOT
    # the "<vendor>.preview" module we asked for, unlike a vendor that simply
    # has no preview.py.
    import importlib as real_importlib

    real_import_module = real_importlib.import_module
    broken_error = ModuleNotFoundError("no module named 'not_a_real_dependency'")
    broken_error.name = "not_a_real_dependency"

    def fake_import(name, *args, **kwargs):
        if name == "apps.providers.cloud.sarvam.preview":
            raise broken_error
        return real_import_module(name, *args, **kwargs)

    with (
        patch("importlib.import_module", side_effect=fake_import),
        patch("apps.providers.preview.logger") as mock_logger,
    ):
        # Act
        import_vendor_previews()

    # Assert: the broken import was logged, not silently swallowed.
    assert mock_logger.warning.called
    assert "sarvam" in mock_logger.warning.call_args.args[1]


def _raise_connect_error(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("boom", request=request)


def _post(handler) -> httpx.Response:
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await post_for_audio(client, "Acme", "https://tts.example/speak", json={"text": "secret text"})

    return _run(run())


@pytest.mark.parametrize(
    ("handler", "message"),
    [
        (lambda _r: httpx.Response(401), "Acme preview failed: 401"),
        (lambda _r: httpx.Response(200, content=b""), "Acme preview returned no audio"),
        (_raise_connect_error, "request failed: ConnectError"),
    ],
)
def test_post_for_audio_maps_failures_to_preview_error_without_request_text(handler, message):
    # Act / Assert
    with pytest.raises(PreviewProviderError, match=message) as exc_info:
        _post(handler)
    assert "secret text" not in str(exc_info.value)


def test_post_for_audio_returns_successful_response():
    # Act
    response = _post(lambda _r: httpx.Response(200, content=b"audio"))

    # Assert
    assert response.content == b"audio"


def test_resolve_wire_language_maps_canonical_id_and_falls_back():
    # Arrange
    capabilities = {"m1": {"languages": {"hi-IN": "hi"}, "settings": {"hi-IN": {}}}}

    # Act / Assert
    assert resolve_wire_language(capabilities, "m1", "hi") == "hi-IN"
    assert resolve_wire_language(capabilities, "unknown-model", "ta") == "ta"


def _run(coro):
    import asyncio

    return asyncio.run(coro)


import_vendor_previews()


@pytest.mark.parametrize("provider", sorted(PREVIEW_ADAPTERS))
def test_tts_config_validates_with_only_save_required_credentials(provider):
    """Creds the save endpoint lets an org store must be enough to build the TTS config.

    Guards against a per-kind auth field being required on the TTS config but
    dropped from the provider-level ``required`` intersection (Bhashini's Orpheus
    creds were), which made every preview fail as an invalid configuration.
    """
    from apps.providers.schema import _config_class, provider_level_auth

    required = (provider_level_auth(provider) or {}).get("required") or []
    _config_class(Kind.TTS, provider).model_validate({k: "x" for k in required})
