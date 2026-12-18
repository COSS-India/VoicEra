"""Unit tests for the generic LID gate, labels, config, and HTTP WAV helper."""

from __future__ import annotations

import json
import os
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from pipecat.audio.vad.vad_analyzer import VADState
from pipecat.frames.frames import Frame, InputAudioRawFrame
from pipecat.processors.frame_processor import FrameDirection

from apps.runtime.services.language_switch.frames import LanguageSwitchFrame
from apps.runtime.services.lid.backends.http import HttpLidBackend
from apps.providers import availability
from apps.runtime.services.lid.config import (
    LidSettings,
    agent_lid_min_seconds,
    agent_switch_mode,
    apply_agent_lid_overrides,
    load_lid_settings,
    uses_dls,
    uses_lid_gate,
)
from apps.runtime.services.lid.labels import resolve_configured_language
from apps.runtime.services.lid.processor import LidGateProcessor
from apps.runtime.services.lid.types import LidResult


class _FakeSwitcher:
    def __init__(self, language: str = "hi") -> None:
        self.active_language = language

    async def apply_language(self, language: str) -> bool:
        self.active_language = language
        return True


class _FakeBackend:
    def __init__(self, result: LidResult | None = None) -> None:
        self.result = result
        self.identify = AsyncMock(side_effect=self._identify)
        self.aclose = AsyncMock()

    async def _identify(self, pcm: bytes, *, sample_rate: int, num_channels: int = 1):
        return self.result


class _ScriptedVad:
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
    audio = b"\x00\x10" * n
    return InputAudioRawFrame(audio=audio, sample_rate=sample_rate, num_channels=1)


def _settings(**overrides) -> LidSettings:
    base = dict(
        url="http://127.0.0.1:8100/v1",
        min_seconds=1.0,
        min_score=0.4,
        timeout_seconds=5.0,
        path="/audio/lid",
        label_map="bhashalid",
    )
    base.update(overrides)
    return LidSettings(**base)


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
    def test_disabled_when_lid_slot_not_deployed(self) -> None:
        with patch.dict(
            os.environ,
            {"MODEL_SERVER_URL": "http://host.docker.internal:8100/v1"},
            clear=False,
        ):
            with patch(
                "apps.runtime.services.lid.config.lid_slot_deployed",
                return_value=False,
            ):
                self.assertIsNone(load_lid_settings())

    def test_enabled_via_model_server_when_deployed(self) -> None:
        with patch.dict(
            os.environ,
            {
                "MODEL_SERVER_URL": "http://127.0.0.1:8100/v1/",
                "LID_MIN_SECONDS": "1.5",
            },
            clear=False,
        ):
            with patch(
                "apps.runtime.services.lid.config.lid_slot_deployed",
                return_value=True,
            ):
                settings = load_lid_settings()
            assert settings is not None
            self.assertEqual(settings.url, "http://127.0.0.1:8100/v1")
            self.assertEqual(settings.path, "/audio/lid")
            self.assertEqual(settings.min_seconds, 1.5)

    def test_enabled_when_live_v1_models_lists_lid(self) -> None:
        availability.clear_deployed_cache()
        body = json.dumps(
            {
                "object": "list",
                "data": [{"id": "bhashalid", "object": "model", "kind": "lid"}],
            }
        ).encode()
        mock_resp = MagicMock()
        mock_resp.read.return_value = body
        mock_resp.__enter__.return_value = mock_resp
        mock_resp.__exit__.return_value = None
        with patch.dict(
            os.environ,
            {"MODEL_SERVER_URL": "http://host.docker.internal:8100/v1"},
            clear=False,
        ):
            with patch("urllib.request.urlopen", return_value=mock_resp) as urlopen:
                settings = load_lid_settings()
        assert settings is not None
        self.assertEqual(settings.url, "http://host.docker.internal:8100/v1")
        self.assertEqual(settings.path, "/audio/lid")
        urlopen.assert_called()
        self.assertEqual(
            urlopen.call_args.args[0],
            "http://host.docker.internal:8100/v1/models",
        )
        availability.clear_deployed_cache()

    def test_agent_switch_mode(self) -> None:
        self.assertEqual(agent_switch_mode({}), "dls")
        self.assertEqual(
            agent_switch_mode({"config": {"language": {"switch_mode": "lid"}}}),
            "lid",
        )
        self.assertEqual(
            agent_switch_mode({"config": {"language": {"switch_mode": "hybrid"}}}),
            "hybrid",
        )
        self.assertEqual(
            agent_switch_mode({"config": {"language": {"switch_mode": "nope"}}}),
            "dls",
        )
        self.assertEqual(
            agent_switch_mode({"config": {"language": {"switch_mode": "llm_tool"}}}),
            "dls",
        )

    def test_mode_helpers(self) -> None:
        self.assertTrue(uses_lid_gate("lid"))
        self.assertTrue(uses_lid_gate("hybrid"))
        self.assertFalse(uses_lid_gate("dls"))
        self.assertTrue(uses_dls("dls"))
        self.assertTrue(uses_dls("hybrid"))
        self.assertFalse(uses_dls("lid"))

    def test_agent_lid_min_seconds_override(self) -> None:
        self.assertIsNone(agent_lid_min_seconds({}))
        self.assertEqual(
            agent_lid_min_seconds(
                {"config": {"language": {"lid_min_seconds": 2.5}}}
            ),
            2.5,
        )
        self.assertEqual(
            agent_lid_min_seconds(
                {"config": {"language": {"lid_min_seconds": 0.1}}}
            ),
            0.5,
        )
        base = LidSettings(url="http://x/v1", min_seconds=1.0)
        overridden = apply_agent_lid_overrides(
            base,
            {"config": {"language": {"lid_min_seconds": 3.0}}},
        )
        self.assertEqual(overridden.min_seconds, 3.0)
        self.assertEqual(
            apply_agent_lid_overrides(base, {}).min_seconds,
            1.0,
        )


class TestHttpWav(unittest.TestCase):
    def test_pcm_to_wav_roundtrip_header(self) -> None:
        pcm = b"\x00\x00" * 160
        wav = HttpLidBackend.pcm16_to_wav_bytes(pcm, sample_rate=16000)
        self.assertTrue(wav.startswith(b"RIFF"))
        self.assertIn(b"WAVE", wav[:16])


class TestProcessorGating(unittest.IsolatedAsyncioTestCase):
    def _capture_push(self, processor: LidGateProcessor) -> list[Frame]:
        pushed: list[Frame] = []

        async def _push(frame: Frame, direction: FrameDirection = FrameDirection.DOWNSTREAM) -> None:
            pushed.append(frame)

        processor.push_frame = _push  # type: ignore[method-assign]
        return pushed

    async def test_short_speech_flushes_without_switch(self) -> None:
        switcher = _FakeSwitcher("hi")
        backend = _FakeBackend()
        vad = _ScriptedVad([VADState.STARTING, VADState.SPEAKING, VADState.QUIET])
        proc = LidGateProcessor(
            settings=_settings(min_seconds=1.0),
            backend=backend,  # type: ignore[arg-type]
            configured_languages=["hi", "kn"],
            stt_switcher=switcher,
            sample_rate=16000,
            vad_analyzer=vad,
        )
        pushed = self._capture_push(proc)

        await proc.process_frame(_pcm_frame(0.3), FrameDirection.DOWNSTREAM)
        await proc.process_frame(_pcm_frame(0.3), FrameDirection.DOWNSTREAM)
        await proc.process_frame(_pcm_frame(0.3), FrameDirection.DOWNSTREAM)

        backend.identify.assert_not_awaited()
        self.assertFalse(any(isinstance(f, LanguageSwitchFrame) for f in pushed))
        self.assertGreaterEqual(
            sum(1 for f in pushed if isinstance(f, InputAudioRawFrame)),
            1,
        )

    async def test_long_speech_switches_language(self) -> None:
        switcher = _FakeSwitcher("hi")
        backend = _FakeBackend(
            LidResult(language="kannada", score=0.91, duration_seconds=1.5, inference_time_ms=40.0)
        )
        vad = _ScriptedVad([VADState.STARTING] + [VADState.SPEAKING] * 3 + [VADState.QUIET])
        proc = LidGateProcessor(
            settings=_settings(min_seconds=1.0, min_score=0.4),
            backend=backend,  # type: ignore[arg-type]
            configured_languages=["hi", "kn"],
            stt_switcher=switcher,
            sample_rate=16000,
            vad_analyzer=vad,
        )
        pushed = self._capture_push(proc)

        for _ in range(5):
            await proc.process_frame(_pcm_frame(0.5), FrameDirection.DOWNSTREAM)

        self.assertEqual(switcher.active_language, "kn")
        switches = [f for f in pushed if isinstance(f, LanguageSwitchFrame)]
        self.assertEqual(len(switches), 1)
        self.assertEqual(switches[0].language, "kn")
        audio_idxs = [i for i, f in enumerate(pushed) if isinstance(f, InputAudioRawFrame)]
        self.assertTrue(audio_idxs)
        # Switch must precede audio so LLM/X-Language update before ASR/completion.
        self.assertLess(pushed.index(switches[0]), audio_idxs[0])

    async def test_failure_passthrough_without_switch(self) -> None:
        switcher = _FakeSwitcher("hi")
        backend = _FakeBackend(None)
        vad = _ScriptedVad([VADState.STARTING] + [VADState.SPEAKING] * 3 + [VADState.QUIET])
        proc = LidGateProcessor(
            settings=_settings(min_seconds=1.0),
            backend=backend,  # type: ignore[arg-type]
            configured_languages=["hi", "kn"],
            stt_switcher=switcher,
            sample_rate=16000,
            vad_analyzer=vad,
        )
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
