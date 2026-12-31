"""Tests for the Smart Turn model wrapper."""

from __future__ import annotations

import threading
from typing import Any

import pytest
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3

from apps.evals.caller.turn_model import TurnModel
from apps.evals.tests.caller.voice import voice

pytestmark = pytest.mark.asyncio

RATE = 16000


async def test_real_model_returns_bool() -> None:
    model = TurnModel(RATE)
    try:
        pcm = voice(1.0) + b"\x00" * (round(0.4 * RATE) * 2)
        assert isinstance(await model.finished(pcm), bool)
        assert isinstance(await model.finished(b"\x00" * (round(0.1 * RATE) * 2)), bool)
    finally:
        await model.close()


@pytest.mark.parametrize(
    ("prediction", "expected"),
    [(1, True), (0, False)],
    ids=["finished", "unfinished"],
)
async def test_runs_off_the_event_loop(
    monkeypatch: pytest.MonkeyPatch, prediction: int, expected: bool
) -> None:
    threads: list[threading.Thread] = []

    def fake_predict(_self: object, _audio: Any) -> dict[str, Any]:
        threads.append(threading.current_thread())
        return {"prediction": prediction, "probability": 0.9}

    monkeypatch.setattr(LocalSmartTurnAnalyzerV3, "_predict_endpoint", fake_predict)
    model = TurnModel(RATE)
    try:
        result = await model.finished(voice(1.0))
    finally:
        await model.close()
    assert threads
    assert all(thread is not threading.main_thread() for thread in threads)
    assert result is expected


async def test_consecutive_calls_are_independent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lengths: list[int] = []

    def fake_predict(_self: object, audio: Any) -> dict[str, Any]:
        lengths.append(len(audio))
        return {"prediction": 0, "probability": 0.9}

    monkeypatch.setattr(LocalSmartTurnAnalyzerV3, "_predict_endpoint", fake_predict)
    model = TurnModel(RATE)
    try:
        await model.finished(voice(2.0))
        await model.finished(voice(0.5))
    finally:
        await model.close()
    assert len(lengths) == 2
    assert lengths[1] < lengths[0]
    assert lengths[1] == pytest.approx(round(0.5 * RATE), abs=round(0.1 * RATE))


async def test_predict_error_is_raised(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(_self: object, _audio: Any) -> dict[str, Any]:
        raise RuntimeError("boom")

    monkeypatch.setattr(LocalSmartTurnAnalyzerV3, "_predict_endpoint", boom)
    model = TurnModel(RATE)
    try:
        with pytest.raises(RuntimeError, match="boom"):
            await model.finished(voice(1.0))
    finally:
        await model.close()


async def test_close_can_be_called_twice() -> None:
    model = TurnModel(RATE)
    await model.close()
    await model.close()
