"""Tests for bot speech detection on the recorder's bot track."""

from __future__ import annotations

import time

import numpy as np
import pytest
from pipecat.frames.frames import (
    InputAudioRawFrame,
    InputTransportMessageFrame,
    InterruptionFrame,
)

from apps.evals.calibration.mock_target import MockBehaviour, MockTarget, tone
from apps.evals.caller.bot_speech import BotSpeech, Utterance, load_vad
from apps.evals.caller.client import CallConnection, split_frames
from apps.evals.caller.recorder import Recorder
from apps.evals.common.config import CallerSettings, load_config
from apps.evals.tests.caller.voice import voice

RATE = 16000
START = 100.0
TOL = 0.1


def _settings(
    gap: float = 0.8,
    confidence: float = 0.7,
    min_speech: float = 0.1,
    follow: bool = True,
) -> CallerSettings:
    return CallerSettings(
        bot_stop_gap_s=gap,
        follow_bot_messages=follow,
        use_turn_model=True,
        turn_check_after_s=0.4,
        give_up_interrupting_s=10.0,
        bot_speech_confidence=confidence,
        bot_min_speech_s=min_speech,
        wait_for_last_answer=True,
        hello_after_silence_s=4.0,
        hello_text="हॅलो?",
        tts_model="bulbul:v3",
        tts_voice="shubh",
    )


def _latest(speech: BotSpeech) -> Utterance:
    assert speech.utterances
    return speech.utterances[-1]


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


def _interrupt(recorder: Recorder, at: float) -> None:
    recorder.received(InterruptionFrame(), START + at)


def _say(recorder: Recorder, kind: str, at: float) -> None:
    recorder.received(
        InputTransportMessageFrame(
            message={"label": "rtvi-ai", "type": f"bot-{kind}-speaking"}
        ),
        START + at,
    )


def _low_noise(seconds: float, rate: int = RATE) -> bytes:
    rng = np.random.default_rng(0)
    return rng.integers(-200, 200, size=round(seconds * rate), dtype="<i2").tobytes()


def _blip(pad: int) -> bytes:
    return b"\x00" * (pad * 2) + voice(0.06) + b"\x00" * (512 * 2)


def test_no_audio_means_no_speech() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings())
    speech.update()
    assert speech.utterances == []
    assert speech.current(5.0) is None
    assert not speech.stopped(now=5.0, asked_from=0.0, asked_to=0.0)


def test_single_utterance_bounds() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings())
    _feed(rec, voice(1.0), at=0.5)
    speech.update()
    utterance = _latest(speech)
    assert utterance.start == pytest.approx(0.5, abs=TOL)
    assert utterance.end == pytest.approx(1.5, abs=TOL)


def test_stopped_advances_with_clock_without_more_audio() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings())
    _feed(rec, voice(1.0), at=0.5)
    speech.update()
    end = _latest(speech).end
    assert not speech.stopped(now=end + 0.7, asked_from=0.0, asked_to=0.0)
    assert speech.stopped(now=end + 0.9, asked_from=0.0, asked_to=0.0)


def test_stop_gap_comes_from_settings() -> None:
    rec = Recorder(rate=RATE, start=START)
    short = BotSpeech(rec, _settings(gap=0.3))
    long = BotSpeech(rec, _settings(gap=2.0))
    _feed(rec, voice(1.0), at=0.5)
    short.update()
    long.update()
    now = _latest(short).end + 0.4
    assert short.stopped(now=now, asked_from=0.0, asked_to=0.0)
    assert not long.stopped(now=now, asked_from=0.0, asked_to=0.0)


def test_since_ignores_earlier_speech_until_new_speech_arrives() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings())
    _feed(rec, voice(1.0), at=0.5)
    speech.update()
    end = _latest(speech).end
    since = end + 0.1
    assert not speech.stopped(now=end + 1.0, asked_from=since, asked_to=since)

    _feed(rec, voice(1.0), at=3.0)
    speech.update()
    end = _latest(speech).end
    assert speech.stopped(now=end + 0.9, asked_from=since, asked_to=since)


def test_short_pause_stays_one_utterance() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings())
    _feed(rec, voice(1.0), at=0.5)
    speech.update()
    first_start = _latest(speech).start
    assert not speech.stopped(now=1.8, asked_from=0.0, asked_to=0.0)

    _feed(rec, voice(1.0), at=1.9)
    speech.update()
    assert len(speech.utterances) == 1
    utterance = _latest(speech)
    assert utterance.start == first_start
    assert utterance.end == pytest.approx(2.9, abs=TOL)


def test_long_pause_starts_new_utterance() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings())
    _feed(rec, voice(1.0), at=0.5)
    speech.update()
    first_start = _latest(speech).start

    _feed(rec, voice(1.0), at=3.0)
    speech.update()
    utterance = _latest(speech)
    assert utterance.start != first_start
    assert utterance.start == pytest.approx(3.0, abs=TOL)
    assert utterance.end == pytest.approx(4.0, abs=TOL)


def test_committed_gap_survives_a_pause_inside_an_answer() -> None:
    # A real agent paused 1.2 s inside one answer (2026-12-29).
    settings = load_config().thresholds.caller
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, settings)
    _feed(rec, voice(0.9), at=0.5)
    speech.update()
    first_end = _latest(speech).end
    assert not speech.stopped(now=first_end + 1.1, asked_from=0.0, asked_to=0.0)

    _feed(rec, voice(1.0), at=0.5 + 0.9 + 1.2)
    speech.update()
    assert len(speech.utterances) == 1
    assert speech.stopped(
        now=_latest(speech).end + settings.bot_stop_gap_s + 0.2,
        asked_from=0.0,
        asked_to=0.0,
    )


def test_trailing_silence_does_not_move_end() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings())
    _feed(rec, voice(1.0), at=0.5)
    speech.update()
    assert _latest(speech).end == pytest.approx(1.5, abs=TOL)

    _feed(rec, b"\x00" * (RATE * 2), at=1.5)
    speech.update()
    assert _latest(speech).end == pytest.approx(1.5, abs=TOL)


def test_burst_uses_play_time() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings())
    _feed(rec, voice(2.0), at=0.5, step=0.0)
    speech.update()
    utterance = _latest(speech)
    assert utterance.start == pytest.approx(0.5, abs=TOL)
    assert utterance.end == pytest.approx(2.5, abs=TOL)
    assert not speech.stopped(now=2.6, asked_from=0.0, asked_to=0.0)
    assert speech.stopped(now=3.4, asked_from=0.0, asked_to=0.0)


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
    assert quiet_speech.utterances == []

    voice_rec = Recorder(rate=RATE, start=START)
    voice_speech = BotSpeech(voice_rec, _settings())
    _feed(voice_rec, voice(1.0), at=0.5)
    voice_speech.update()
    assert voice_speech.utterances


def test_quiet_voice_is_heard() -> None:
    quiet = (np.frombuffer(voice(1.0), dtype="<i2") // 10).astype("<i2").tobytes()
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings())
    _feed(rec, quiet, at=0.5)
    speech.update()
    utterance = _latest(speech)
    assert utterance.start == pytest.approx(0.5, abs=TOL)
    assert utterance.end == pytest.approx(1.5, abs=TOL)


def test_confidence_threshold_is_applied() -> None:
    rec = Recorder(rate=RATE, start=START)
    strict = BotSpeech(rec, _settings(confidence=1.0))
    normal = BotSpeech(rec, _settings(confidence=0.5))
    _feed(rec, voice(1.0), at=0.5)
    strict.update()
    normal.update()
    assert strict.utterances == []
    assert normal.utterances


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

    ref = _latest(speech_40ms)
    once = _latest(speech_once)
    each = _latest(speech_each)
    assert once.start == pytest.approx(ref.start, abs=0.05)
    assert once.end == pytest.approx(ref.end, abs=0.05)
    assert each == once


def test_8khz_works() -> None:
    rec = Recorder(rate=8000, start=START)
    speech = BotSpeech(rec, _settings())
    _feed(rec, voice(1.0, 8000), at=0.5)
    speech.update()
    utterance = _latest(speech)
    assert utterance.start == pytest.approx(0.5, abs=TOL)
    assert utterance.end == pytest.approx(1.5, abs=TOL)


def test_unsupported_rate_raises() -> None:
    rec = Recorder(rate=24000, start=START)
    with pytest.raises(ValueError, match="24000"):
        BotSpeech(rec, _settings())


def test_old_tail_is_not_an_answer() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings())
    _feed(rec, voice(3.2), at=2.0)
    speech.update()
    assert not speech.stopped(now=6.1, asked_from=3.0, asked_to=5.0)
    assert not speech.stopped(now=9.0, asked_from=3.0, asked_to=5.0)

    _feed(rec, voice(1.0), at=9.5)
    speech.update()
    assert not speech.stopped(now=10.0, asked_from=3.0, asked_to=5.0)
    assert speech.stopped(now=11.5, asked_from=3.0, asked_to=5.0)


def test_answer_begun_before_our_line_ends_counts() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings())
    _feed(rec, voice(2.0), at=2.7)
    speech.update()
    assert speech.stopped(now=5.6, asked_from=1.0, asked_to=3.0)


def test_reply_cut_short_inside_our_line_is_not_an_answer() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings())
    _feed(rec, voice(1.0), at=2.0)
    speech.update()
    assert not speech.stopped(now=4.1, asked_from=1.0, asked_to=4.0)


def test_greeting_stops_after_gap() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings())
    _feed(rec, voice(1.0), at=0.0)
    speech.update()
    assert speech.stopped(now=_latest(speech).end + 0.9, asked_from=0.0, asked_to=0.0)


def test_burst_holding_two_utterances() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings())
    pcm = voice(4.0) + b"\x00" * (RATE * 2) + voice(3.0)
    _feed(rec, pcm, at=0.0, step=0.02)
    speech.update()

    assert len(speech.utterances) == 2
    first = speech.current(2.0)
    second = speech.current(6.0)
    assert first is not None
    assert first.start == pytest.approx(0.0, abs=TOL)
    assert first.end == pytest.approx(4.0, abs=TOL)
    assert second is not None
    assert second.start == pytest.approx(5.0, abs=TOL)
    assert second.end == pytest.approx(8.0, abs=TOL)
    assert speech.stopped(now=4.9, asked_from=0.0, asked_to=0.0)
    assert not speech.stopped(now=6.0, asked_from=0.0, asked_to=0.0)


def test_blip_is_ignored_when_min_speech_is_set() -> None:
    heard_unfiltered = False
    for pad in (0, 128, 256, 384):
        rec = Recorder(rate=RATE, start=START)
        filtered = BotSpeech(rec, _settings())
        unfiltered = BotSpeech(rec, _settings(min_speech=0.0))
        _feed(rec, _blip(pad), at=0.5)
        filtered.update()
        unfiltered.update()
        assert filtered.utterances == []
        heard_unfiltered = heard_unfiltered or bool(unfiltered.utterances)
    assert heard_unfiltered


def test_short_word_is_heard() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings())
    _feed(rec, voice(0.3), at=0.5)
    speech.update()
    assert len(speech.utterances) == 1
    utterance = speech.utterances[0]
    assert utterance.start == pytest.approx(0.5, abs=TOL)
    assert utterance.end == pytest.approx(0.8, abs=TOL)


def test_blip_after_finished_answer_does_not_create_utterance() -> None:
    heard_unfiltered = False
    for pad in (0, 128, 256, 384):
        rec = Recorder(rate=RATE, start=START)
        filtered = BotSpeech(rec, _settings())
        unfiltered = BotSpeech(rec, _settings(min_speech=0.0))
        _feed(rec, voice(1.0), at=0.5)
        filtered.update()
        unfiltered.update()
        _feed(rec, _blip(pad), at=3.0)
        filtered.update()
        unfiltered.update()
        assert len(filtered.utterances) == 1
        assert filtered.utterances[0].start == pytest.approx(0.5, abs=TOL)
        assert filtered.utterances[0].end == pytest.approx(1.5, abs=TOL)
        heard_unfiltered = heard_unfiltered or _latest(unfiltered).start > 2.9
    assert heard_unfiltered


def test_separate_blips_do_not_add_up_to_speech() -> None:
    for pad in (0, 128, 256, 384):
        rec = Recorder(rate=RATE, start=START)
        speech = BotSpeech(rec, _settings())
        blip = _blip(pad)
        for i in range(4):
            _feed(rec, blip, at=0.5 + i * 0.3)
        speech.update()
        assert speech.utterances == []


def test_broken_detector_raises_runtime_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings())

    def boom(*args: object, **kwargs: object) -> object:
        raise OSError("model broken")

    monkeypatch.setattr(speech._vad, "_model", boom)
    _feed(rec, voice(0.2), at=0.5)
    with pytest.raises(RuntimeError, match="speech detector"):
        speech.update()


@pytest.mark.parametrize("update_before", [False, True])
def test_interruption_trims_buffered_speech(update_before: bool) -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings())
    _feed(rec, voice(8.0), at=0.0, step=0.02)
    if update_before:
        speech.update()
    _interrupt(rec, 4.0)
    speech.update()
    assert len(speech.utterances) == 1
    assert speech.utterances[0].end == pytest.approx(4.0, abs=TOL)
    assert not speech.stopped(now=4.9, asked_from=0.0, asked_to=0.0)


def test_reply_after_interruption_starts_new_utterance() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings())
    _feed(rec, voice(8.0), at=0.0, step=0.02)
    speech.update()
    _interrupt(rec, 4.0)
    speech.update()
    _feed(rec, voice(1.0), at=4.3)
    speech.update()
    assert len(speech.utterances) == 2
    assert speech.utterances[1].start == pytest.approx(4.3, abs=TOL)
    assert speech.stopped(now=6.3, asked_from=3.5, asked_to=4.2)


def test_interruption_drops_unplayed_future_utterance() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings())
    pcm = voice(2.0) + b"\x00" * (RATE * 2) + voice(2.0)
    _feed(rec, pcm, at=0.0, step=0.0)
    speech.update()
    _interrupt(rec, 1.5)
    speech.update()
    assert len(speech.utterances) == 1
    assert speech.utterances[0].end == pytest.approx(1.5, abs=TOL)


def test_interruption_after_finished_speech_changes_nothing() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings())
    _feed(rec, voice(1.0), at=0.5)
    speech.update()
    before = [(u.start, u.end) for u in speech.utterances]
    _interrupt(rec, 5.0)
    speech.update()
    assert [(u.start, u.end) for u in speech.utterances] == before


def test_two_interruptions_before_single_update() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings())
    _feed(rec, voice(4.0), at=0.0, step=0.0)
    _interrupt(rec, 2.0)
    _feed(rec, voice(4.0), at=2.3, step=0.0)
    _interrupt(rec, 4.0)
    speech.update()
    assert len(speech.utterances) == 2
    assert speech.utterances[0].start == pytest.approx(0.0, abs=TOL)
    assert speech.utterances[0].end == pytest.approx(2.0, abs=TOL)
    assert speech.utterances[1].start == pytest.approx(2.3, abs=TOL)
    assert speech.utterances[1].end == pytest.approx(4.0, abs=TOL)


@pytest.mark.asyncio
async def test_interruption_end_to_end() -> None:
    behaviour = MockBehaviour(greeting=voice(3.0), pace=2.0, stop_delay_s=0.2)
    async with MockTarget(behaviour=behaviour) as target:
        start = time.monotonic()
        rec = Recorder(rate=RATE, start=start)
        speech = BotSpeech(rec, _settings())
        async with CallConnection(
            target.url(), rate=RATE, on_frame=rec.received
        ) as conn:
            for frame in split_frames(b"\x00" * (RATE * 2)):
                await conn.send_frame(frame)
            for frame in split_frames(tone(0.3, RATE)):
                await conn.send_frame(frame)
            for frame in split_frames(b"\x00" * (round(1.2 * RATE) * 2)):
                await conn.send_frame(frame)
    speech.update()
    assert len(speech.utterances) == 1
    expected_end = target.calls[0].spoken[0].end - start
    assert speech.utterances[0].end == pytest.approx(expected_end, abs=0.15)
    assert expected_end < 2.0


@pytest.mark.parametrize("step", [None, 0.0], ids=["realtime", "burst"])
def test_speaking_for_counts_play_time(step: float | None) -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings())
    _feed(rec, voice(3.0), at=1.0, step=step)
    speech.update()
    assert speech.speaking_for(0.9, since=0.0) is None
    assert speech.speaking_for(2.0, since=0.0) == pytest.approx(1.0, abs=TOL)
    assert speech.speaking_for(2.0, since=1.6) == pytest.approx(0.4, abs=TOL)
    assert isinstance(speech.speaking_for(4.05, since=0.0), float)
    assert speech.speaking_for(4.4, since=0.0) is None


def test_speaking_for_resets_after_pause() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings())
    _feed(rec, voice(1.0), at=1.0)
    _feed(rec, voice(2.0), at=3.5)
    speech.update()
    assert speech.speaking_for(2.5, since=0.0) is None
    assert speech.speaking_for(4.0, since=0.0) == pytest.approx(0.5, abs=TOL)


def test_speaking_for_stops_after_interruption() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings())
    _feed(rec, voice(4.0), at=0.0, step=0.0)
    _interrupt(rec, 2.0)
    speech.update()
    assert speech.speaking_for(1.5, since=0.0) == pytest.approx(1.5, abs=TOL)
    assert speech.speaking_for(2.3, since=0.0) is None


def test_quiet_for_tracks_silence_since_speech_or_since() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings())
    assert speech.quiet_for(2.0, since=0.0) == 2.0

    _feed(rec, voice(1.0), at=1.0)
    speech.update()
    assert speech.quiet_for(4.0, since=0.0) == pytest.approx(2.0, abs=TOL)
    assert speech.quiet_for(4.0, since=3.0) == pytest.approx(1.0, abs=TOL)


def test_quiet_for_non_positive_while_burst_still_playing() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings())
    _feed(rec, voice(4.0), at=0.0, step=0.0)
    speech.update()
    assert speech.quiet_for(1.0, since=0.0) <= 0.0


def test_short_reply_after_long_silence_is_heard() -> None:
    # Long digital silence used to dull Silero, so a one-word reply could be missed.
    missed: list[float] = []
    for step in range(4, 33):
        gap = step / 4
        rec = Recorder(rate=RATE, start=START)
        speech = BotSpeech(rec, _settings())
        _feed(rec, voice(0.6), at=0.0)
        speech.update()
        _feed(rec, voice(0.6), at=0.6 + gap)
        speech.update()
        if (
            len(speech.utterances) != 2
            or abs(speech.utterances[1].start - (0.6 + gap)) > TOL
        ):
            missed.append(gap)
    assert missed == []


def test_digital_silence_is_not_sent_to_the_detector(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    vad = load_vad(RATE)
    original = vad.voice_confidence
    seen: list[bytes] = []

    def record(window: bytes) -> float:
        seen.append(window)
        return original(window)

    monkeypatch.setattr(vad, "voice_confidence", record)
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings(), vad=vad)
    _feed(rec, voice(0.4), at=0.0)
    _feed(rec, voice(0.4), at=5.0)
    speech.update()

    assert seen
    assert all(any(window) for window in seen)
    assert len(speech.utterances) == 2


def test_started_waits_through_a_pause() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings(gap=3.0))
    _say(rec, "started", 1.0)
    _feed(rec, voice(1.0), at=1.0)
    speech.update()
    assert not speech.stopped(now=4.9, asked_from=0.0, asked_to=0.0)
    assert speech.stopped(now=5.2, asked_from=0.0, asked_to=0.0)


def test_started_counts_sound_not_speech() -> None:
    # Real shape of 2026-12-29: non-speech audio arrives during a pause after speech.
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings(gap=3.0))
    _say(rec, "started", 1.0)
    _feed(rec, voice(0.8), at=1.0)
    _feed(rec, _low_noise(0.6), at=4.4)
    speech.update()
    assert not speech.stopped(now=5.0, asked_from=0.0, asked_to=0.0)


def test_stopped_message_gives_the_turn() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings(gap=3.0))
    _say(rec, "started", 1.0)
    _feed(rec, voice(1.0), at=1.0)
    _say(rec, "stopped", 2.3)
    speech.update()
    assert speech.stopped(now=2.35, asked_from=0.0, asked_to=0.0)


def test_stopped_message_waits_for_sound_to_end() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings(gap=3.0))
    _feed(rec, voice(2.0), at=1.0, step=0.0)
    _say(rec, "stopped", 1.5)
    speech.update()
    assert not speech.stopped(now=2.5, asked_from=0.0, asked_to=0.0)
    assert speech.stopped(now=3.4, asked_from=0.0, asked_to=0.0)


def test_old_stopped_message_does_not_end_a_new_answer() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings(gap=3.0))
    _say(rec, "started", 0.5)
    _feed(rec, voice(0.5), at=0.5)
    _say(rec, "stopped", 1.1)
    speech.update()
    speech.we_spoke(2.0)
    _feed(rec, voice(1.0), at=4.0)
    speech.update()
    assert not speech.stopped(now=5.5, asked_from=2.0, asked_to=3.0)
    assert speech.stopped(now=8.2, asked_from=2.0, asked_to=3.0)


def test_stopped_from_an_interruption_does_not_end_the_next_answer() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings(gap=3.0))
    _say(rec, "started", 1.0)
    _feed(rec, voice(3.0), at=1.0, step=0.0)
    _interrupt(rec, 2.0)
    _say(rec, "stopped", 2.0)
    _say(rec, "started", 4.0)
    _feed(rec, voice(1.0), at=4.0)
    speech.update()
    assert not speech.stopped(now=5.6, asked_from=2.0, asked_to=3.0)
    _say(rec, "stopped", 5.7)
    assert speech.stopped(now=5.75, asked_from=2.0, asked_to=3.0)


def test_started_again_waits_again() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings(gap=3.0))
    _say(rec, "started", 1.0)
    _feed(rec, voice(1.0), at=1.0)
    _say(rec, "stopped", 2.3)
    _say(rec, "started", 2.4)
    speech.update()
    assert not speech.stopped(now=2.6, asked_from=0.0, asked_to=0.0)
    _feed(rec, voice(1.0), at=2.4)
    speech.update()
    assert not speech.stopped(now=3.8, asked_from=0.0, asked_to=0.0)


def test_messages_off_uses_silence_only() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings(gap=3.0, follow=False))
    _say(rec, "started", 1.0)
    _feed(rec, voice(1.0), at=1.0)
    _say(rec, "stopped", 2.2)
    speech.update()
    assert not speech.stopped(now=2.6, asked_from=0.0, asked_to=0.0)
    assert speech.stopped(now=5.2, asked_from=0.0, asked_to=0.0)


def test_messages_off_ignores_started() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings(gap=3.0, follow=False))
    _say(rec, "started", 1.0)
    _feed(rec, voice(1.0), at=1.0)
    _feed(rec, _low_noise(2.0), at=4.0)
    speech.update()
    # The hiss plays until 6.0; Silero may take its first 0.1 s for speech.
    assert speech.stopped(now=7.4, asked_from=0.0, asked_to=0.0)


def test_speech_after_our_line_is_a_new_answer() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings(gap=3.0))
    _feed(rec, voice(0.5), at=0.5)
    speech.update()
    speech.we_spoke(1.5)
    _feed(rec, voice(1.0), at=3.0)
    speech.update()
    assert len(speech.utterances) == 2
    assert speech.utterances[1].start == pytest.approx(3.0, abs=TOL)


def test_our_line_over_the_agent_does_not_split_its_speech() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings(gap=3.0))
    pcm = voice(2.0)
    half = RATE * 2
    _feed(rec, pcm[:half], at=1.0)
    speech.update()
    speech.we_spoke(2.0)
    _feed(rec, pcm[half:], at=2.0)
    speech.update()
    assert len(speech.utterances) == 1


def test_our_line_in_a_tiny_pause_does_not_split() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings(gap=3.0))
    _feed(rec, voice(0.5), at=1.0)
    speech.update()
    speech.we_spoke(_latest(speech).end + 0.1)
    _feed(rec, voice(0.5), at=1.8)
    speech.update()
    assert len(speech.utterances) == 1
