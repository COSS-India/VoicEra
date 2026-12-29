"""Tests for bot speech detection on the recorder's bot track."""

from __future__ import annotations

import numpy as np
import pytest
from pipecat.frames.frames import InputAudioRawFrame

from apps.evals.calibration.mock_target import tone
from apps.evals.caller.bot_speech import BotSpeech
from apps.evals.caller.recorder import Recorder
from apps.evals.common.config import CallerSettings
from apps.evals.tests.caller.voice import voice

RATE = 16000
START = 100.0
TOL = 0.1


def _settings(gap: float = 0.8, confidence: float = 0.7) -> CallerSettings:
    return CallerSettings(bot_stop_gap_s=gap, bot_speech_confidence=confidence)


def _feed(
    recorder: Recorder,
    pcm: bytes,
    *,
    at: float,
    step: float | None = None,
) -> None:
    rate = recorder.rate
    samples = round(rate * 0.04)
    chunk_bytes = samples * 2
    dt = samples / rate if step is None else step
    for idx, offset in enumerate(range(0, len(pcm), chunk_bytes)):
        chunk = pcm[offset : offset + chunk_bytes]
        recorder.received(InputAudioRawFrame(chunk, rate, 1), START + at + idx * dt)


def _low_noise(seconds: float, rate: int = RATE) -> bytes:
    rng = np.random.default_rng(0)
    return rng.integers(-200, 200, size=round(seconds * rate), dtype="<i2").tobytes()


def test_no_audio_means_no_speech() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings())
    speech.update()
    assert speech.start is None
    assert speech.end is None
    assert not speech.stopped(now=5.0, since=0.0)


def test_single_utterance_bounds() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings())
    _feed(rec, voice(1.0), at=0.5)
    speech.update()
    assert speech.start == pytest.approx(0.5, abs=TOL)
    assert speech.end == pytest.approx(1.5, abs=TOL)


def test_stopped_advances_with_clock_without_more_audio() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings())
    _feed(rec, voice(1.0), at=0.5)
    speech.update()
    assert speech.end is not None
    assert not speech.stopped(now=speech.end + 0.7, since=0.0)
    assert speech.stopped(now=speech.end + 0.9, since=0.0)


def test_stop_gap_comes_from_settings() -> None:
    rec = Recorder(rate=RATE, start=START)
    short = BotSpeech(rec, _settings(gap=0.3))
    long = BotSpeech(rec, _settings(gap=2.0))
    _feed(rec, voice(1.0), at=0.5)
    short.update()
    long.update()
    assert short.end is not None
    now = short.end + 0.4
    assert short.stopped(now=now, since=0.0)
    assert not long.stopped(now=now, since=0.0)


def test_since_ignores_earlier_speech_until_new_speech_arrives() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings())
    _feed(rec, voice(1.0), at=0.5)
    speech.update()
    assert speech.end is not None
    since = speech.end + 0.1
    assert not speech.stopped(now=speech.end + 1.0, since=since)

    _feed(rec, voice(1.0), at=3.0)
    speech.update()
    assert speech.end is not None
    assert speech.stopped(now=speech.end + 0.9, since=since)


def test_short_pause_stays_one_utterance() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings())
    _feed(rec, voice(1.0), at=0.5)
    speech.update()
    first_start = speech.start
    assert first_start is not None
    assert speech.end is not None
    assert not speech.stopped(now=1.8, since=0.0)

    _feed(rec, voice(1.0), at=1.9)
    speech.update()
    assert speech.start == first_start
    assert speech.end == pytest.approx(2.9, abs=TOL)


def test_long_pause_starts_new_utterance() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings())
    _feed(rec, voice(1.0), at=0.5)
    speech.update()
    first_start = speech.start
    assert first_start is not None

    _feed(rec, voice(1.0), at=3.0)
    speech.update()
    assert speech.start != first_start
    assert speech.start == pytest.approx(3.0, abs=TOL)
    assert speech.end == pytest.approx(4.0, abs=TOL)


def test_trailing_silence_does_not_move_end() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings())
    _feed(rec, voice(1.0), at=0.5)
    speech.update()
    assert speech.end == pytest.approx(1.5, abs=TOL)

    _feed(rec, b"\x00" * (RATE * 2), at=1.5)
    speech.update()
    assert speech.end == pytest.approx(1.5, abs=TOL)


def test_burst_uses_play_time() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings())
    _feed(rec, voice(2.0), at=0.5, step=0.0)
    speech.update()
    assert speech.start == pytest.approx(0.5, abs=TOL)
    assert speech.end == pytest.approx(2.5, abs=TOL)
    assert not speech.stopped(now=2.6, since=0.0)
    assert speech.stopped(now=3.4, since=0.0)


@pytest.mark.parametrize(
    "non_speech",
    [tone(1.0), _low_noise(1.0)],
    ids=["tone", "low-noise"],
)
def test_non_speech_is_ignored_while_voice_is_heard(non_speech: bytes) -> None:
    quiet_rec = Recorder(rate=RATE, start=START)
    quiet_speech = BotSpeech(quiet_rec, _settings())
    _feed(quiet_rec, non_speech, at=0.5)
    quiet_speech.update()
    assert quiet_speech.start is None

    voice_rec = Recorder(rate=RATE, start=START)
    voice_speech = BotSpeech(voice_rec, _settings())
    _feed(voice_rec, voice(1.0), at=0.5)
    voice_speech.update()
    assert voice_speech.start is not None


def test_quiet_voice_is_heard() -> None:
    quiet = (np.frombuffer(voice(1.0), dtype="<i2") // 10).astype("<i2").tobytes()
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings())
    _feed(rec, quiet, at=0.5)
    speech.update()
    assert speech.start == pytest.approx(0.5, abs=TOL)
    assert speech.end == pytest.approx(1.5, abs=TOL)


def test_confidence_threshold_is_applied() -> None:
    rec = Recorder(rate=RATE, start=START)
    strict = BotSpeech(rec, _settings(confidence=1.0))
    normal = BotSpeech(rec, _settings(confidence=0.5))
    _feed(rec, voice(1.0), at=0.5)
    strict.update()
    normal.update()
    assert strict.start is None
    assert normal.start is not None


def test_odd_chunk_sizes_and_incremental_updates() -> None:
    pcm = voice(1.0)

    rec_40ms = Recorder(rate=RATE, start=START)
    speech_40ms = BotSpeech(rec_40ms, _settings())
    _feed(rec_40ms, pcm, at=0.5)
    speech_40ms.update()

    rec_100 = Recorder(rate=RATE, start=START)
    speech_once = BotSpeech(rec_100, _settings())
    speech_each = BotSpeech(rec_100, _settings())
    step = 100 / RATE
    for idx, offset in enumerate(range(0, len(pcm), 200)):
        chunk = pcm[offset : offset + 200]
        rec_100.received(InputAudioRawFrame(chunk, RATE, 1), START + 0.5 + idx * step)
        speech_each.update()
    speech_once.update()

    assert speech_40ms.start is not None
    assert speech_40ms.end is not None
    assert speech_once.start == pytest.approx(speech_40ms.start, abs=0.05)
    assert speech_once.end == pytest.approx(speech_40ms.end, abs=0.05)
    assert speech_each.start == speech_once.start
    assert speech_each.end == speech_once.end


def test_8khz_works() -> None:
    rec = Recorder(rate=8000, start=START)
    speech = BotSpeech(rec, _settings())
    _feed(rec, voice(1.0, 8000), at=0.5)
    speech.update()
    assert speech.start == pytest.approx(0.5, abs=TOL)
    assert speech.end == pytest.approx(1.5, abs=TOL)


def test_unsupported_rate_raises() -> None:
    rec = Recorder(rate=24000, start=START)
    with pytest.raises(ValueError, match="24000"):
        BotSpeech(rec, _settings())
