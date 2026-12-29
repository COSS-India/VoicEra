"""Tests for the offline scripted-caller demo tool."""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np
import pytest

from apps.evals.contracts import TestCall
from apps.evals.tests.caller.voice import voice
from apps.evals.tests.common.test_storage import sample
from apps.evals.tools import demo
from apps.evals.tools.demo import CASES, main


def _speak(text: str) -> bytes:
    return voice(0.06 * len(text))


@pytest.mark.parametrize("name", CASES)
def test_demo_cases(
    name: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([name], tmp_path, _speak) == 0
    out = capsys.readouterr().out
    assert name in out
    if name == "too-short":
        assert "invalid, error: the answer ended before the planned interruption" in out
    else:
        assert "valid, scenario_end" in out
        assert "invalid" not in out

    with wave.open(str(tmp_path / f"{name}.wav"), "rb") as wav:
        assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (
            2,
            2,
            16000,
        )
        pcm = (
            np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")
            .astype(np.int32)
            .reshape(-1, 2)
        )
    assert pcm.size > 0
    assert np.abs(pcm[:, 0]).max() > 327
    assert np.abs(pcm[:, 1]).max() > 327
    assert np.argmax(np.abs(pcm[:, 1]) > 327) < np.argmax(np.abs(pcm[:, 0]) > 327)


def test_unknown_case(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["nonsense"], tmp_path, _speak) != 0
    captured = capsys.readouterr()
    output = captured.out + captured.err
    for name in CASES:
        assert name in output
    assert list(tmp_path.iterdir()) == []


def test_unexpected_outcome_is_reported(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    async def fake_play(name: str, out: Path, speak: demo.Voice) -> TestCall:
        return sample(
            TestCall,
            "test_call.json",
            status="invalid",
            end_reason="error",
            error="boom",
        )

    monkeypatch.setattr(demo, "play", fake_play)
    assert main(["normal"], tmp_path, _speak) != 0
    captured = capsys.readouterr()
    assert "boom" in captured.out + captured.err
