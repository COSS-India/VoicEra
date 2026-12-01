"""English ↔ Hindi switch for an Amul agent on Cartesia STT and Sarvam TTS.

Amul's ``<lang:CODE>`` becomes a ``LanguageSwitchFrame``. The STT and TTS
switchers turn that into ``STTUpdateSettingsFrame`` / ``TTSUpdateSettingsFrame``
on the shared services.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from pipecat.frames.frames import LLMContextFrame
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.frame_processor import FrameDirection

from apps.providers.adapters.amul.catalog import DEFAULT_LLM_MODEL
from apps.runtime.services.language_switch.frames import LanguageSwitchFrame
from apps.runtime.services.language_switch.pool import _build_switcher_for_kind


def _stack(language: str) -> dict:
    return {
        "stt_config": {
            "provider": "cartesia",
            "model": "ink-whisper",
            "language": language,
            "api_key": "test-cartesia",
        },
        "tts_config": {
            "provider": "sarvam",
            "model": "bulbul:v3",
            "language": language,
            "voice": "shubh",
            "speed": 1.0,
            "api_key": "test-sarvam",
        },
        "llm_config": {
            "provider": "amul",
            "model": DEFAULT_LLM_MODEL,
            "bearer_token": "test-amul",
        },
    }


class _Socket:
    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send(self, data: str) -> None:
        self.sent.append(data)


def _code(value: object) -> str:
    return str(getattr(value, "value", value))


@pytest.mark.asyncio
async def test_amul_marker_switches_cartesia_and_sarvam_between_english_and_hindi():
    stacks = {"en": _stack("en"), "hi": _stack("hi")}
    stt_switcher = _build_switcher_for_kind(
        kind="stt", primary="en", ordered_langs=["en", "hi"], stacks=stacks
    )
    tts_switcher = _build_switcher_for_kind(
        kind="tts", primary="en", ordered_langs=["en", "hi"], stacks=stacks
    )
    llm_switcher = _build_switcher_for_kind(
        kind="llm", primary="en", ordered_langs=["en", "hi"], stacks=stacks
    )

    stt = stt_switcher.strategy.active_service
    tts = tts_switcher.strategy.active_service
    llm = llm_switcher.strategy.active_service
    assert stt is stt_switcher._routes["hi"].service
    assert tts is tts_switcher._routes["hi"].service
    assert llm._allowed_langs == frozenset({"en", "hi"})
    assert _code(stt._settings.language) == "en"
    assert tts._settings.language == "en-IN"

    socket = _Socket()
    tts._websocket = socket
    stt._request_reconnect = AsyncMock()

    spoken: list[str] = []

    async def push_frame(frame, direction=FrameDirection.DOWNSTREAM):
        if isinstance(frame, LanguageSwitchFrame):
            await stt_switcher.process_frame(frame, direction)
            await tts_switcher.process_frame(frame, direction)
            return
        text = getattr(frame, "text", None)
        if isinstance(text, str):
            spoken.append(text)

    worker = MagicMock()
    worker.queue_frame = AsyncMock()
    setup = MagicMock()
    setup.pipeline_worker = worker
    setup.observer = None
    llm._setup = setup
    llm.push_frame = push_frame
    llm.start_processing_metrics = AsyncMock()
    llm.stop_processing_metrics = AsyncMock()
    llm.start_ttfb_metrics = AsyncMock()
    llm.stop_ttfb_metrics = AsyncMock()

    async def say(payload: bytes, query: str) -> None:
        spoken.clear()

        async def aiter_bytes():
            yield payload

        response = AsyncMock()
        response.status_code = 200
        response.aiter_bytes = aiter_bytes
        stream_cm = AsyncMock()
        stream_cm.__aenter__.return_value = response
        stream_cm.__aexit__.return_value = None
        client = MagicMock()
        client.is_closed = False
        client.stream.return_value = stream_cm
        llm._client = client
        context = LLMContext(messages=[{"role": "user", "content": query}])
        await llm.process_frame(LLMContextFrame(context=context), FrameDirection.DOWNSTREAM)

    await say(b"<lang:hi> aapke paas chaar pashu hain", "speak in hindi")
    assert stt_switcher.active_language == "hi"
    assert tts_switcher.active_language == "hi"
    assert _code(stt._settings.language) == "hi"
    assert tts._settings.language == "hi-IN"
    assert "target_language_code" in socket.sent[-1] and "hi-IN" in socket.sent[-1]
    assert "chaar" in "".join(spoken)
    assert "lang" not in "".join(spoken).lower()

    await say(b"<lang:en> you have five animals", "speak in english")
    assert stt_switcher.active_language == "en"
    assert tts_switcher.active_language == "en"
    assert _code(stt._settings.language) == "en"
    assert tts._settings.language == "en-IN"
    assert "en-IN" in socket.sent[-1]
    assert "five animals" in "".join(spoken)
