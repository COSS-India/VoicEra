"""Tests for calls where the caller and the agent speak at the same time."""

from __future__ import annotations

from pathlib import Path

import pytest

from apps.evals.calibration.mock_target import MockBehaviour, MockTarget
from apps.evals.caller.bot_speech import BotSpeech
from apps.evals.caller.recorder import Recorder
from apps.evals.common.config import load_config
from apps.evals.tests.caller.test_bot_speech import (
    RATE,
    START,
    _feed,
    _interrupt,
    _low_noise,
    _say,
    _settings,
)
from apps.evals.tests.caller.test_bot_speech_turn_model import _FakeModel, _let_run
from apps.evals.tests.caller.test_scripted import _turn
from apps.evals.tests.caller.test_scripted_stress import (
    _first_loud_after,
    _prepare_clips,
    _run_single,
)
from apps.evals.tests.caller.voice import voice

LINE = {"asked_from": 0.5, "asked_to": 1.1}
MESSAGES = ("bot-started-speaking", "bot-stopped-speaking")


@pytest.fixture(autouse=True)
def _eval_org(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVAL_ORG_ID", "eval_org")


def _talked_over(model: _FakeModel | None = None) -> tuple[Recorder, BotSpeech]:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings(gap=3.0), turn_model=model)  # type: ignore[arg-type]
    pcm = voice(3.0)
    _feed(rec, pcm[:RATE], at=0.0)
    speech.update()
    speech.we_spoke(0.5)
    _feed(rec, pcm[RATE:], at=0.5)
    speech.update()
    return rec, speech


def test_answer_after_an_ignored_interruption() -> None:
    rec, speech = _talked_over()
    _say(rec, "started", 0.0)
    _say(rec, "stopped", 3.05)
    assert not speech.stopped(now=3.3, **LINE)

    _say(rec, "started", 4.0)
    _feed(rec, voice(1.0), at=4.0)
    _say(rec, "stopped", 5.05)
    speech.update()
    assert len(speech.utterances) == 2
    assert speech.stopped(now=5.3, **LINE)


# Below zero: "started" comes just before the old speech has finished playing.
@pytest.mark.parametrize(
    ("pause", "asked_in_pause"),
    [(-0.04, False), (0.02, True), (0.1, True), (0.5, False)],
)
def test_answer_soon_after_an_ignored_interruption(
    pause: float, asked_in_pause: bool
) -> None:
    rec, speech = _talked_over()
    _say(rec, "stopped", 3.005)
    if asked_in_pause:
        assert not speech.stopped(now=3.0 + pause, **LINE)

    _say(rec, "started", 3.0 + pause)
    _feed(rec, voice(1.0), at=3.0 + pause)
    speech.update()
    _say(rec, "stopped", 4.05 + pause)
    assert len(speech.utterances) == 2
    assert speech.stopped(now=4.3 + pause, **LINE)


def test_end_of_the_ignored_speech_read_after_stopped_is_not_an_answer() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings(gap=3.0))
    pcm = voice(3.0)
    cut = round(2.6 * RATE) * 2
    _feed(rec, pcm[:cut], at=0.0)
    speech.update()
    speech.we_spoke(0.5)
    _feed(rec, pcm[cut:], at=2.6)
    _say(rec, "stopped", 3.0)
    speech.update()
    assert len(speech.utterances) == 1
    assert not speech.stopped(now=3.3, **LINE)


def test_answer_in_two_parts_is_one_answer() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings(gap=3.0))
    speech.we_spoke(0.5)
    for at in (2.0, 3.4):
        _say(rec, "started", at)
        _feed(rec, voice(1.0), at=at)
        speech.update()
        _say(rec, "stopped", at + 1.05)
    assert len(speech.utterances) == 1


def test_started_message_is_ignored_when_messages_are_off() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings(gap=3.0, follow=False))
    _feed(rec, voice(3.0), at=0.0)
    speech.update()
    speech.we_spoke(0.5)
    _say(rec, "started", 3.5)
    _feed(rec, voice(1.0), at=3.5)
    speech.update()
    assert len(speech.utterances) == 1


@pytest.mark.asyncio
async def test_answer_after_an_ignored_interruption_without_messages() -> None:
    model = _FakeModel([True, True])
    rec, speech = _talked_over(model)
    assert not speech.stopped(now=3.5, **LINE)
    await _let_run()
    assert not speech.stopped(now=3.5, **LINE)

    _feed(rec, voice(1.0), at=4.0)
    speech.update()
    assert len(speech.utterances) == 2
    assert not speech.stopped(now=5.5, **LINE)
    await _let_run()
    assert speech.stopped(now=5.5, **LINE)


def test_pause_in_the_ignored_speech_is_not_an_answer() -> None:
    rec, speech = _talked_over()
    _say(rec, "started", 0.0)
    assert not speech.stopped(now=4.5, **LINE)

    _feed(rec, voice(1.0), at=4.8)
    speech.update()
    assert len(speech.utterances) == 1
    _say(rec, "stopped", 5.85)
    assert not speech.stopped(now=6.1, **LINE)


def test_ignored_and_then_silent_keeps_waiting() -> None:
    rec, speech = _talked_over()
    _say(rec, "stopped", 3.05)
    for now in (3.3, 10.0, 60.0):
        assert not speech.stopped(now=now, **LINE)
        assert not speech.answer_over(now=now, **LINE)


@pytest.mark.parametrize("messages", [True, False], ids=["messages", "no-messages"])
@pytest.mark.parametrize("cut_at", [2.1, 2.5])
def test_cut_off_reply_is_not_the_answer(messages: bool, cut_at: float) -> None:
    line = {"asked_from": 0.5, "asked_to": 2.0}
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings(gap=3.0))
    if messages:
        _say(rec, "started", 1.7)
    _feed(rec, voice(0.6), at=1.7)
    _interrupt(rec, cut_at)
    if messages:
        _say(rec, "stopped", cut_at)
    speech.update()
    assert not speech.stopped(now=2.8, **line)
    assert not speech.stopped(now=5.7, **line)

    if messages:
        _say(rec, "started", 6.0)
    _feed(rec, voice(1.0), at=6.0)
    if messages:
        _say(rec, "stopped", 7.05)
    speech.update()
    assert speech.stopped(now=7.3 if messages else 10.2, **line)


def test_interrupting_old_speech_does_not_spoil_the_answer() -> None:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings(gap=3.0))
    _say(rec, "started", 0.0)
    _feed(rec, voice(1.0), at=0.0)
    _say(rec, "stopped", 1.05)
    speech.update()
    speech.we_spoke(2.0)
    _interrupt(rec, 3.2)
    _say(rec, "started", 5.0)
    _feed(rec, voice(1.0), at=5.0)
    _say(rec, "stopped", 6.05)
    speech.update()
    assert speech.stopped(now=6.3, asked_from=2.0, asked_to=3.0)


def test_answer_over_after_the_quiet_time() -> None:
    line = {"asked_from": 0.5, "asked_to": 1.5}
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(
        rec, _settings(gap=3.0).model_copy(update={"give_up_interrupting_s": 5.0})
    )
    assert not speech.answer_over(now=2.0, **line)

    _say(rec, "started", 3.0)
    _feed(rec, voice(1.5), at=3.0)
    _say(rec, "stopped", 4.55)
    speech.update()
    assert not speech.answer_over(now=4.0, **line)
    assert not speech.answer_over(now=7.8, **line)
    assert not speech.answer_over(now=9.2, **line)
    assert speech.answer_over(now=9.8, **line)


def test_cut_off_reply_is_not_over() -> None:
    line = {"asked_from": 0.5, "asked_to": 1.5}
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings(gap=3.0))
    _feed(rec, voice(1.5), at=3.0)
    _interrupt(rec, 4.0)
    speech.update()
    assert not speech.answer_over(now=9.0, **line)


def test_answer_is_not_over_while_sound_arrives() -> None:
    line = {"asked_from": 0.5, "asked_to": 1.5}
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(
        rec, _settings(gap=3.0).model_copy(update={"give_up_interrupting_s": 3.0})
    )
    _say(rec, "started", 3.0)
    _feed(rec, voice(1.0), at=3.0)
    _feed(rec, _low_noise(1.0), at=6.5)
    speech.update()
    assert not speech.answer_over(now=7.6, **line)


def test_answer_after_one_moment_can_still_be_interrupted() -> None:
    line = {"asked_from": 0.5, "asked_to": 1.5}
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, _settings(gap=3.0))
    _say(rec, "started", 3.0)
    _feed(rec, voice(0.6), at=3.0)
    _say(rec, "stopped", 3.65)
    speech.update()
    assert not speech.answer_over(now=8.0, **line)

    _say(rec, "started", 8.5)
    _feed(rec, voice(1.0), at=8.5)
    speech.update()
    assert not speech.answer_over(now=9.4, **line)


@pytest.mark.asyncio
async def test_call_sees_the_answer_after_an_ignored_interruption(
    tmp_path: Path,
) -> None:
    turns = [
        _turn(
            "line1.wav",
            start={"during_bot_speech_offset_s": 0.5},
            behaviour="talk_over",
        ),
        _turn("line2.wav"),
    ]
    scenario, caller = await _prepare_clips(
        tmp_path,
        {"line1.wav": voice(0.6), "line2.wav": voice(0.6)},
        turns=turns,
        settings=load_config().thresholds.caller,
    )
    behaviour = MockBehaviour(
        greeting=voice(3.0),
        stop_delay_s=None,
        reply=voice(0.6),
        reply_delays_s=(3.0,),
        messages=MESSAGES,
    )
    mock = MockTarget(behaviour=behaviour)
    result, spans = await _run_single(scenario, caller, mock)
    assert (result.status, result.end_reason) == ("valid", "scenario_end")
    assert len(spans) == 2
    mock_call = mock.calls[0]
    spoken = mock_call.spoken
    assert len(spoken) >= 2
    assert _first_loud_after(mock_call, spoken[1].end) - spoken[1].end < 1.0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("greeting_s", "delay_s", "clip_silence_s"),
    [(3.0, 0.5, 0.0), (1.3, 0.6, 1.0)],
    ids=["no-pause", "silent-clip-end"],
)
async def test_call_sees_an_answer_soon_after_an_ignored_interruption(
    tmp_path: Path, greeting_s: float, delay_s: float, clip_silence_s: float
) -> None:
    start = {"during_bot_speech_offset_s": 0.5}
    turns = [_turn("line1.wav", start=start, behaviour="talk_over"), _turn("line2.wav")]
    silence = b"\x00" * (round(clip_silence_s * RATE) * 2)
    scenario, caller = await _prepare_clips(
        tmp_path,
        {"line1.wav": voice(0.6) + silence, "line2.wav": voice(0.6)},
        turns=turns,
        settings=load_config().thresholds.caller,
    )
    mock = MockTarget(
        behaviour=MockBehaviour(
            greeting=voice(greeting_s),
            stop_delay_s=None,
            reply=voice(0.8),
            reply_delays_s=(delay_s,),
            messages=MESSAGES,
        )
    )
    result, spans = await _run_single(scenario, caller, mock)
    assert (result.status, result.end_reason) == ("valid", "scenario_end")
    assert len(spans) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("behaviour", ["talk_over", "hang_up_mid_answer"])
async def test_answer_too_short_to_interrupt_is_invalid(
    tmp_path: Path, behaviour: str
) -> None:
    start = {"during_bot_speech_offset_s": 2.0}
    second = (
        _turn("line2.wav", start=start, behaviour=behaviour)
        if behaviour == "talk_over"
        else {"behaviour": behaviour, "start": start}
    )
    turns = [_turn("line1.wav"), second]
    clips = {"line1.wav": voice(0.6)}
    if behaviour == "talk_over":
        clips["line2.wav"] = voice(0.6)
    settings = load_config().thresholds.caller.model_copy(
        update={"give_up_interrupting_s": 4.0}
    )
    scenario, caller = await _prepare_clips(
        tmp_path,
        clips,
        turns=turns,
        settings=settings,
    )
    mock = MockTarget(
        behaviour=MockBehaviour(
            greeting=voice(0.5),
            reply=voice(1.0),
            reply_delays_s=(0.5,),
            messages=MESSAGES,
        )
    )
    result, spans = await _run_single(scenario, caller, mock)
    assert (result.status, result.end_reason, result.error) == (
        "invalid",
        "error",
        "the answer ended before the planned interruption",
    )
    assert len(spans) == 1


@pytest.mark.asyncio
async def test_fixed_time_line_long_after_the_answer_still_plays(
    tmp_path: Path,
) -> None:
    turns = [_turn("line1.wav"), _turn("line2.wav", start={"at_s": 8.0})]
    clips = {"line1.wav": voice(0.6), "line2.wav": voice(0.6)}
    settings = load_config().thresholds.caller.model_copy(
        update={"give_up_interrupting_s": 2.0}
    )
    scenario, caller = await _prepare_clips(
        tmp_path,
        clips,
        turns=turns,
        settings=settings,
    )
    mock = MockTarget(
        behaviour=MockBehaviour(
            greeting=voice(0.5),
            reply=voice(0.6),
            reply_delays_s=(0.5,),
            messages=MESSAGES,
        )
    )
    result, spans = await _run_single(scenario, caller, mock)
    assert (result.status, result.end_reason, result.error) == (
        "valid",
        "scenario_end",
        None,
    )
    assert len(spans) == 2
