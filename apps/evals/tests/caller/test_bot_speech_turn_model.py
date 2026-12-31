"""Tests for asking the turn model when the agent sends no messages."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from typing import Any

import pytest

from apps.evals.caller import scripted
from apps.evals.caller.bot_speech import BotSpeech
from apps.evals.caller.recorder import Recorder
from apps.evals.common.config import CallerSettings
from apps.evals.tests.caller.test_bot_speech import RATE, START, _feed, _say, _settings
from apps.evals.tests.caller.test_scripted import (
    _prepare,
    _run_call,
)
from apps.evals.tests.caller.test_scripted import (
    _settings as _scripted_settings,
)
from apps.evals.tests.caller.voice import voice

pytestmark = pytest.mark.asyncio


class _FakeModel:
    def __init__(self, verdicts: list[bool | Exception] | None = None) -> None:
        self.verdicts: list[bool | Exception] = list(verdicts or [])
        self.asked: list[bytes] = []
        self.closed = False

    async def finished(self, pcm: bytes) -> bool:
        self.asked.append(pcm)
        verdict = self.verdicts.pop(0)
        if isinstance(verdict, Exception):
            raise verdict
        return verdict

    async def close(self) -> None:
        self.closed = True


class _WaitingModel:
    def __init__(self) -> None:
        self.gate = asyncio.Event()
        self.asked: list[bytes] = []
        self.closed = False

    async def finished(self, pcm: bytes) -> bool:
        self.asked.append(pcm)
        await self.gate.wait()
        return True

    async def close(self) -> None:
        self.closed = True


async def _let_run() -> None:
    await asyncio.sleep(0)
    await asyncio.sleep(0)


def _after_one_second_of_speech(
    model: _FakeModel | _WaitingModel,
    settings: CallerSettings | None = None,
) -> tuple[Recorder, BotSpeech]:
    rec = Recorder(rate=RATE, start=START)
    speech = BotSpeech(rec, settings or _settings(gap=3.0), turn_model=model)  # type: ignore[arg-type]
    _feed(rec, voice(1.0), at=1.0)
    speech.update()
    return rec, speech


def _ours(speech: BotSpeech, now: float) -> bool:
    return speech.stopped(now=now, asked_from=0.0, asked_to=0.0)


async def test_model_says_finished() -> None:
    model = _FakeModel([True])
    _, speech = _after_one_second_of_speech(model)

    assert not _ours(speech, 2.3)
    await _let_run()
    assert model.asked == []
    assert not _ours(speech, 2.5)
    await _let_run()
    assert _ours(speech, 2.5)
    assert len(model.asked) == 1


async def test_model_says_not_finished_waits_for_the_backup() -> None:
    model = _FakeModel([False])
    _, speech = _after_one_second_of_speech(model)

    assert not _ours(speech, 2.5)
    await _let_run()
    assert not _ours(speech, 2.5)
    assert not _ours(speech, 4.5)
    await _let_run()
    assert not _ours(speech, 4.5)
    assert _ours(speech, 5.2)
    assert len(model.asked) == 1


async def test_each_pause_is_checked_once() -> None:
    model = _FakeModel([False, True])
    rec, speech = _after_one_second_of_speech(model)

    assert not _ours(speech, 2.5)
    await _let_run()
    assert not _ours(speech, 2.5)
    assert len(model.asked) == 1

    _feed(rec, voice(1.0), at=3.0)
    speech.update()
    assert not _ours(speech, 4.2)
    assert not _ours(speech, 4.5)
    await _let_run()
    assert _ours(speech, 4.5)
    assert len(model.asked) == 2


async def test_old_verdict_is_dropped_when_the_agent_speaks_again() -> None:
    model = _WaitingModel()
    rec, speech = _after_one_second_of_speech(model)

    assert not _ours(speech, 2.5)
    await _let_run()
    assert len(model.asked) == 1

    _feed(rec, voice(1.0), at=2.6)
    speech.update()
    model.gate.set()
    await _let_run()
    assert not _ours(speech, 3.7)


async def test_model_hears_the_answer_and_the_pause() -> None:
    tail = round(0.3 * RATE) * 2

    model = _FakeModel([True])
    _, speech = _after_one_second_of_speech(model)
    _ours(speech, 2.5)
    await _let_run()
    assert len(model.asked) == 1
    assert len(model.asked[0]) == pytest.approx(
        (2.5 - 0.5) * RATE * 2, abs=0.1 * RATE * 2
    )
    assert model.asked[0][-tail:] == b"\x00" * tail

    long_rec = Recorder(rate=RATE, start=START)
    long_model = _FakeModel([True])
    long_speech = BotSpeech(long_rec, _settings(gap=3.0), turn_model=long_model)  # type: ignore[arg-type]
    _feed(long_rec, voice(10.0), at=1.0)
    long_speech.update()
    _ours(long_speech, 11.5)
    await _let_run()
    assert len(long_model.asked) == 1
    assert len(long_model.asked[0]) <= 8 * RATE * 2
    assert long_model.asked[0][-tail:] == b"\x00" * tail


async def test_model_is_not_asked_when_the_agent_sends_messages() -> None:
    rec = Recorder(rate=RATE, start=START)
    model = _FakeModel([True])
    speech = BotSpeech(rec, _settings(gap=3.0), turn_model=model)  # type: ignore[arg-type]
    _say(rec, "started", 1.0)
    _feed(rec, voice(1.0), at=1.0)
    _say(rec, "stopped", 2.3)
    speech.update()
    assert _ours(speech, 2.35)
    await _let_run()
    assert model.asked == []

    rec2 = Recorder(rate=RATE, start=START)
    model2 = _FakeModel([True])
    speech2 = BotSpeech(rec2, _settings(gap=3.0), turn_model=model2)  # type: ignore[arg-type]
    _say(rec2, "started", 1.0)
    _feed(rec2, voice(1.0), at=1.0)
    speech2.update()
    assert not _ours(speech2, 2.8)
    await _let_run()
    assert model2.asked == []


async def test_model_can_be_switched_off() -> None:
    model = _FakeModel([True])
    settings = _settings(gap=3.0).model_copy(update={"use_turn_model": False})
    _, speech = _after_one_second_of_speech(model, settings)

    assert not _ours(speech, 2.5)
    await _let_run()
    assert not _ours(speech, 2.5)
    assert model.asked == []


async def test_model_failure_is_raised() -> None:
    model = _FakeModel([RuntimeError("boom")])
    _, speech = _after_one_second_of_speech(model)

    assert not _ours(speech, 2.5)
    await _let_run()
    with pytest.raises(RuntimeError, match="boom"):
        _ours(speech, 2.5)


async def test_close_closes_the_model() -> None:
    rec = Recorder(rate=RATE, start=START)
    model = _FakeModel()
    speech = BotSpeech(rec, _settings(gap=3.0), turn_model=model)  # type: ignore[arg-type]
    await speech.close()
    assert model.closed is True


async def test_turn_model_is_loaded_only_when_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    loaded: list[tuple[int, int]] = []
    loop_tid = threading.get_ident()

    class FakeTurnModel:
        def __init__(self, rate: int) -> None:
            loaded.append((rate, threading.get_ident()))

    monkeypatch.setattr(scripted, "TurnModel", FakeTurnModel, raising=False)
    await _prepare(
        tmp_path / "off",
        {"line.wav": voice(0.5)},
        settings=_scripted_settings(wait_for_last_answer=False),
    )
    assert loaded == []

    await _prepare(
        tmp_path / "on",
        {"line.wav": voice(0.5)},
        settings=_scripted_settings(wait_for_last_answer=False).model_copy(
            update={"use_turn_model": True}
        ),
    )
    assert len(loaded) == 1
    assert loaded[0][0] == RATE
    assert loaded[0][1] != loop_tid


async def test_talk_closes_the_turn_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models: list[Any] = []

    class FakeTurnModel:
        def __init__(self, rate: int) -> None:
            self.rate = rate
            self.closed = False
            models.append(self)

        async def finished(self, pcm: bytes) -> bool:
            return True

        async def close(self) -> None:
            self.closed = True

    monkeypatch.setattr(scripted, "TurnModel", FakeTurnModel, raising=False)
    caller = await _prepare(
        tmp_path,
        {"line1.wav": voice(0.5)},
        settings=_scripted_settings(wait_for_last_answer=False).model_copy(
            update={"use_turn_model": True}
        ),
    )
    await _run_call(caller, [(0.0, voice(0.5))])
    assert len(models) == 1
    assert models[0].closed is True
