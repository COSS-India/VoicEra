"""Unit tests for Anuvani-LID labels, WAV client helper, and gating processor."""

from __future__ import annotations

import os
import unittest
from unittest.mock import AsyncMock, patch

from pipecat.audio.vad.vad_analyzer import VADState
from pipecat.frames.frames import Frame, InputAudioRawFrame
from pipecat.processors.frame_processor import FrameDirection

from apps.runtime.services.language_switch.frames import LanguageSwitchFrame
from apps.runtime.services.lid.client import AnuvaniLidClient, LidPrediction
from apps.runtime.services.lid.config import AnuvaniLidSettings, load_anuvani_lid_settings
from apps.runtime.services.lid.labels import resolve_configured_language
from apps.runtime.services.lid.processor import AnuvaniLidProcessor


class _FakeSwitcher:
    def __init__(self, language: str = "hi") -> None:
        self.active_language = language

    async def apply_language(self, language: str) -> bool:
        self.active_language = language
        return True


class _ScriptedVad:
    """Returns scripted VAD states in order (last state repeats)."""

    def __init__(self, states: list[VADState]) -> None:
        self._states = list(states)
        self._i = 0

    def set_sample_rate(self, sample_rate: int) -> None:
        self.sample_rate = sample_rate

    async def analyze_audio(self, buffer: bytes) -> VADState:
        if self._i < len(self._states):
            state = self._states[self._i]
            self._i += 1
            return state
        return self._states[-1]


def _pcm_frame(seconds: float, sample_rate: int = 16000) -> InputAudioRawFrame:
    n = int(sample_rate * seconds)
    audio = b"\x00\x10" * n  # non-zero-ish 16-bit mono
    return InputAudioRawFrame(audio=audio, sample_rate=sample_rate, num_channels=1)


def _settings(**overrides) -> AnuvaniLidSettings:
    base = dict(
        url="http://127.0.0.1:8010",
        min_seconds=1.0,
        min_score=0.4,
        timeout_seconds=5.0,
    )
    base.update(overrides)
    return AnuvaniLidSettings(**base)


class TestLabels(unittest.TestCase):
    def test_hindi_maps_when_configured(self) -> None:
        self.assertEqual(resolve_configured_language("hindi", ["hi", "kn"]), "hi")

    def test_unknown_label_rejected(self) -> None:
        self.assertIsNone(resolve_configured_language("klingon", ["hi", "kn"]))

    def test_label_not_in_agent_config(self) -> None:
        self.assertIsNone(resolve_configured_language("tamil", ["hi", "kn"]))

    def test_english_prefers_en_then_variant(self) -> None:
        self.assertEqual(resolve_configured_language("english", ["hi", "en-US"]), "en-US")
        self.assertEqual(resolve_configured_language("english", ["en", "en-US"]), "en")


class TestConfig(unittest.TestCase):
    def test_disabled_without_url(self) -> None:
        with patch.dict(os.environ, {"ANUVANI_LID_URL": ""}, clear=False):
            os.environ.pop("ANUVANI_LID_URL", None)
            self.assertIsNone(load_anuvani_lid_settings())

    def test_loads_url(self) -> None:
        with patch.dict(
            os.environ,
            {
                "ANUVANI_LID_URL": "http://127.0.0.1:8010/",
                "ANUVANI_LID_MIN_SECONDS": "1.5",
            },
            clear=False,
        ):
            settings = load_anuvani_lid_settings()
            assert settings is not None
            self.assertEqual(settings.url, "http://127.0.0.1:8010")
            self.assertEqual(settings.min_seconds, 1.5)


class TestClientWav(unittest.TestCase):
    def test_pcm_to_wav_roundtrip_header(self) -> None:
        pcm = b"\x00\x00" * 160
        wav = AnuvaniLidClient.pcm16_to_wav_bytes(pcm, sample_rate=16000)
        self.assertTrue(wav.startswith(b"RIFF"))
        self.assertIn(b"WAVE", wav[:16])


class TestProcessorGating(unittest.IsolatedAsyncioTestCase):
    def _capture_push(self, processor: AnuvaniLidProcessor) -> list[Frame]:
        pushed: list[Frame] = []

        async def _push(frame: Frame, direction: FrameDirection = FrameDirection.DOWNSTREAM) -> None:
            pushed.append(frame)

        processor.push_frame = _push  # type: ignore[method-assign]
        return pushed

    async def test_short_speech_flushes_without_switch(self) -> None:
        switcher = _FakeSwitcher("hi")
        # Quiet → Starting → Speaking (short) → Quiet
        vad = _ScriptedVad(
            [VADState.STARTING, VADState.SPEAKING, VADState.QUIET]
        )
        proc = AnuvaniLidProcessor(
            settings=_settings(min_seconds=1.0),
            configured_languages=["hi", "kn"],
            stt_switcher=switcher,
            sample_rate=16000,
            vad_analyzer=vad,
        )
        identify = AsyncMock(return_value=None)
        proc._client.identify = identify  # type: ignore[method-assign]
        pushed = self._capture_push(proc)

        # ~0.5s chunks: start + speak + end → under 1s total held (1.0s buffer bytes
        # but stop fires on third frame after 1.0s of held audio from two frames?
        # Use smaller chunks so held duration stays under 1s.
        await proc.process_frame(_pcm_frame(0.3), FrameDirection.DOWNSTREAM)
        await proc.process_frame(_pcm_frame(0.3), FrameDirection.DOWNSTREAM)
        await proc.process_frame(_pcm_frame(0.3), FrameDirection.DOWNSTREAM)

        identify.assert_not_awaited()
        self.assertFalse(any(isinstance(f, LanguageSwitchFrame) for f in pushed))
        self.assertGreaterEqual(
            sum(1 for f in pushed if isinstance(f, InputAudioRawFrame)),
            1,
        )

    async def test_long_speech_switches_language(self) -> None:
        switcher = _FakeSwitcher("hi")
        # Enough SPEAKING frames to cross 1s before QUIET
        vad = _ScriptedVad(
            [VADState.STARTING]
            + [VADState.SPEAKING] * 3
            + [VADState.QUIET]
        )
        proc = AnuvaniLidProcessor(
            settings=_settings(min_seconds=1.0, min_score=0.4),
            configured_languages=["hi", "kn"],
            stt_switcher=switcher,
            sample_rate=16000,
            vad_analyzer=vad,
        )
        proc._client.identify = AsyncMock(  # type: ignore[method-assign]
            return_value=LidPrediction(
                language="kannada",
                score=0.91,
                duration_seconds=1.5,
                inference_time_ms=40.0,
            )
        )
        pushed = self._capture_push(proc)

        # STARTING + 3×SPEAKING + QUIET → five frames; held duration ≥ 1s
        for _ in range(5):
            await proc.process_frame(_pcm_frame(0.5), FrameDirection.DOWNSTREAM)

        self.assertEqual(switcher.active_language, "kn")
        switches = [f for f in pushed if isinstance(f, LanguageSwitchFrame)]
        self.assertEqual(len(switches), 1)
        self.assertEqual(switches[0].language, "kn")
        # Audio is flushed to STT before LanguageSwitchFrame (TTS/LLM propagation).
        audio_idxs = [
            i for i, f in enumerate(pushed) if isinstance(f, InputAudioRawFrame)
        ]
        self.assertTrue(audio_idxs)
        self.assertGreater(pushed.index(switches[0]), audio_idxs[0])

    async def test_failure_passthrough_without_switch(self) -> None:
        switcher = _FakeSwitcher("hi")
        vad = _ScriptedVad([VADState.STARTING] + [VADState.SPEAKING] * 3 + [VADState.QUIET])
        proc = AnuvaniLidProcessor(
            settings=_settings(min_seconds=1.0),
            configured_languages=["hi", "kn"],
            stt_switcher=switcher,
            sample_rate=16000,
            vad_analyzer=vad,
        )
        proc._client.identify = AsyncMock(return_value=None)  # type: ignore[method-assign]
        pushed = self._capture_push(proc)

        for _ in range(5):
            await proc.process_frame(_pcm_frame(0.5), FrameDirection.DOWNSTREAM)

        self.assertFalse(any(isinstance(f, LanguageSwitchFrame) for f in pushed))
        self.assertGreaterEqual(
            sum(1 for f in pushed if isinstance(f, InputAudioRawFrame)),
            1,
        )


if __name__ == "__main__":
    unittest.main()
