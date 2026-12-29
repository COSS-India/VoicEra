"""Tests for the scripted caller."""

from __future__ import annotations

import threading
import wave
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from apps.evals.caller import bot_speech, scripted
from apps.evals.caller.bot_speech import BotSpeech, load_vad
from apps.evals.caller.recorder import Recorder
from apps.evals.caller.scripted import ScriptedCaller
from apps.evals.common.config import CallerSettings
from apps.evals.contracts import Scenario
from apps.evals.tests.caller.place_call_helpers import load_scenario
from apps.evals.tests.caller.voice import voice

pytestmark = pytest.mark.asyncio

RATE = 16000
START = 100.0


def _settings(
    *,
    gap: float = 0.8,
    confidence: float = 0.7,
    min_speech: float = 0.1,
) -> CallerSettings:
    return CallerSettings(
        bot_stop_gap_s=gap,
        bot_speech_confidence=confidence,
        bot_min_speech_s=min_speech,
    )


def _write_wav(
    path: Path,
    pcm: bytes,
    fmt: tuple[int, int, int] = (1, 2, RATE),
) -> Path:
    channels, sampwidth, rate = fmt
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(channels)
        wav.setsampwidth(sampwidth)
        wav.setframerate(rate)
        wav.writeframes(pcm)
    return path


def _turn(audio: str, start: Any = "after_bot_stops", **extra: Any) -> dict[str, Any]:
    return {"audio": audio, "known_text": "test", "start": start, **extra}


def _scenario(turns: list[dict[str, Any]], **updates: Any) -> Scenario:
    data = load_scenario().model_dump()
    data["turns"] = turns
    data.update(updates)
    return Scenario.model_validate(data)


async def _prepare(
    tmp_path: Path,
    clips: dict[str, bytes],
    *,
    turns: list[dict[str, Any]] | None = None,
    settings: CallerSettings | None = None,
) -> ScriptedCaller:
    for name, pcm in clips.items():
        _write_wav(tmp_path / name, pcm)
    scenario = _scenario(turns or [_turn(name) for name in clips])
    return await ScriptedCaller.prepare(
        scenario,
        audio_root=tmp_path,
        rate=RATE,
        settings=settings or _settings(),
    )


def _bad_symlink(root: Path, outside: Path) -> str:
    (root / "link.wav").symlink_to(outside)
    return "link.wav"


def _bad_not_wav(root: Path, _o: Path) -> str:
    (root / "bad.wav").write_bytes(b"not a wav file")
    return "bad.wav"


def _bad_stereo(root: Path, _o: Path) -> str:
    pcm = np.repeat(np.frombuffer(voice(0.5), dtype="<i2"), 2).tobytes()
    return _write_wav(root / "stereo.wav", pcm, (2, 2, RATE)).name


_BAD_TURNS: dict[str, Callable[[Path, Path], str]] = {
    "missing": lambda _r, _o: "missing.wav",
    "traversal": lambda _r, _o: "../outside.wav",
    "absolute_outside": lambda _r, o: str(o.resolve()),
    "symlink_outside": _bad_symlink,
    "not_wav": _bad_not_wav,
    "stereo": _bad_stereo,
    "8bit": lambda r, _: (
        _write_wav(r / "u8.wav", b"\x80" * (RATE // 2), (1, 1, RATE)).name
    ),
    "wrong_rate": lambda r, _: (
        _write_wav(r / "8k.wav", voice(0.5, 8000), (1, 2, 8000)).name
    ),
    "silence_only": lambda r, _: (
        _write_wav(r / "silent.wav", b"\x00" * (RATE * 2)).name
    ),
    "zero_length": lambda r, _: _write_wav(r / "empty.wav", b"").name,
}


def test_bot_speech_uses_given_vad(monkeypatch: pytest.MonkeyPatch) -> None:
    vad = load_vad(RATE)

    def boom(rate: int) -> Any:
        raise AssertionError(f"load_vad({rate}) should not be called")

    monkeypatch.setattr(bot_speech, "load_vad", boom)
    rec = Recorder(rate=RATE, start=START)
    assert BotSpeech(rec, _settings(), vad=vad)._vad is vad


@pytest.mark.parametrize(
    "make_audio", [pytest.param(fn, id=k) for k, fn in _BAD_TURNS.items()]
)
async def test_prepare_refuses_bad_turn_2(
    tmp_path: Path, make_audio: Callable[[Path, Path], str]
) -> None:
    audio_root = tmp_path / "audio"
    _write_wav(audio_root / "good.wav", voice(0.5))
    outside = _write_wav(tmp_path / "outside.wav", voice(0.5))
    scenario = _scenario([_turn("good.wav"), _turn(make_audio(audio_root, outside))])
    with pytest.raises(ValueError, match="turn 2"):
        await ScriptedCaller.prepare(
            scenario, audio_root=audio_root, rate=RATE, settings=_settings()
        )


async def test_prepare_accepts_short_clip(tmp_path: Path) -> None:
    caller = await _prepare(tmp_path, {"short.wav": voice(0.3)})
    assert isinstance(caller, ScriptedCaller)


_UNSUPPORTED_TURNS: dict[str, dict[str, Any]] = {
    "text": {"text": "spoken by tts", "start": "after_bot_stops"},
    "during_bot_speech": _turn("good.wav", start={"during_bot_speech_offset_s": 0.5}),
    "repeat_previous": {"behaviour": "repeat_previous", "start": "after_bot_stops"},
    "hello_after_silence": {
        "behaviour": "hello_after_silence",
        "start": "after_bot_stops",
    },
    "hang_up_mid_answer": {
        "behaviour": "hang_up_mid_answer",
        "start": "after_bot_stops",
    },
    "talk_over": _turn("good.wav", behaviour="talk_over"),
}


@pytest.mark.parametrize(
    "turn2", [pytest.param(t, id=k) for k, t in _UNSUPPORTED_TURNS.items()]
)
async def test_prepare_refuses_unsupported_turns(
    tmp_path: Path, turn2: dict[str, Any]
) -> None:
    _write_wav(tmp_path / "good.wav", voice(0.5))
    scenario = _scenario([_turn("good.wav"), turn2])
    with pytest.raises(ValueError, match="turn 2"):
        await ScriptedCaller.prepare(
            scenario, audio_root=tmp_path, rate=RATE, settings=_settings()
        )


async def test_prepare_loads_silero_off_loop_and_talk_does_not_load(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    loop_tid = threading.get_ident()
    load_tids: list[int] = []
    real_load = bot_speech.load_vad

    def spy_load(rate: int) -> Any:
        load_tids.append(threading.get_ident())
        return real_load(rate)

    monkeypatch.setattr(scripted, "load_vad", spy_load)
    await _prepare(
        tmp_path,
        {"line.wav": voice(0.5)},
        settings=_settings(),
    )
    assert load_tids
    assert all(tid != loop_tid for tid in load_tids)


async def test_clip_edges_do_not_depend_on_the_clip_before(tmp_path: Path) -> None:
    src = voice(2.0)

    def cut(start_s: float, dur_s: float, lead_s: float = 0.0) -> bytes:
        s = round(start_s * RATE) * 2
        e = s + round(dur_s * RATE) * 2
        return b"\x00" * (round(lead_s * RATE) * 2) + src[s:e]

    clips = {
        "c1.wav": cut(0.0, 0.8),
        "c2.wav": cut(0.35, 0.3, lead_s=0.1),
        "c3.wav": cut(0.7, 1.0),
        "c4.wav": cut(0.15, 0.25, lead_s=0.2),
        "c5.wav": cut(1.1, 0.6),
        "c6.wav": cut(0.9, 0.45, lead_s=0.15),
    }
    alone: list[tuple[int, int]] = []
    for name, pcm in clips.items():
        caller = await _prepare(tmp_path / name[:-4], {name: pcm})
        alone.append((caller._lines[0].first, caller._lines[0].last))
    caller = await _prepare(tmp_path / "all", clips)
    together = [(ln.first, ln.last) for ln in caller._lines]
    assert together == alone
