"""Tests for the scripted caller."""

from __future__ import annotations

import asyncio
import io
import itertools
import json
import threading
import time
import wave
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np
import pytest
from pipecat.frames.frames import InputAudioRawFrame, InterruptionFrame

from apps.evals.calibration.mock_target import MockBehaviour, MockTarget
from apps.evals.caller import bot_speech, scripted
from apps.evals.caller.bot_speech import BotSpeech, load_vad
from apps.evals.caller.client import FRAME_SAMPLES, CallClosed
from apps.evals.caller.place_call import place_call
from apps.evals.caller.recorder import Recorder
from apps.evals.caller.scripted import ScriptedCaller, Tts
from apps.evals.common.config import CallerSettings
from apps.evals.contracts import Scenario
from apps.evals.tests.caller.place_call_helpers import (
    RUN_ID,
    SetupOpts,
    assert_saved_files,
    load_scenario,
    make_setup,
    ws_base,
)
from apps.evals.tests.caller.voice import voice

pytestmark = pytest.mark.asyncio

RATE = 16000
START = 100.0
TOL = 0.15
_FRAME_BYTES = FRAME_SAMPLES * 2
_CHUNK_S = 0.04


def _settings(
    *,
    gap: float = 0.8,
    wait_for_last_answer: bool = True,
    hello_after_silence_s: float = 4.0,
    hello_text: str = "हॅलो?",
) -> CallerSettings:
    return CallerSettings(
        bot_stop_gap_s=gap,
        follow_bot_messages=True,
        use_turn_model=False,
        turn_check_after_s=0.4,
        give_up_interrupting_s=10.0,
        bot_speech_confidence=0.7,
        bot_min_speech_s=0.1,
        wait_for_last_answer=wait_for_last_answer,
        hello_after_silence_s=hello_after_silence_s,
        hello_text=hello_text,
        tts_model="bulbul:v3",
        tts_voice="shubh",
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


def _speech_spans(frames_jsonl: bytes) -> list[tuple[float, float]]:
    sent = [
        ln
        for raw in frames_jsonl.decode("utf-8").splitlines()
        if (ln := json.loads(raw)).get("dir") == "sent"
    ]
    return [
        (
            float(g[0]["t"]),
            float(g[-1]["t"]) + int(g[-1]["samples"]) / int(g[-1]["rate"]),
        )
        for ok, grp in itertools.groupby(sent, key=lambda ln: ln.get("speech") is True)
        if ok and (g := list(grp))
    ]


def _read_wav_pcm(wav_bytes: bytes) -> bytes:
    with wave.open(io.BytesIO(wav_bytes), "rb") as wav:
        return wav.readframes(wav.getnframes())


def _is_loud(pcm: bytes) -> bool:
    if len(pcm) < 2:
        return False
    samples = np.frombuffer(pcm[: len(pcm) & ~1], dtype="<i2")
    return bool(samples.size and int(np.max(np.abs(samples))) > 327)


_Schedule = list[tuple[float, bytes | InterruptionFrame]]


class FakeCall:
    """Fake CallConnection with a deterministic frame clock and scheduled bot audio."""

    _start = START

    def __init__(
        self,
        recorder: Recorder,
        schedule: _Schedule,
        *,
        ends_at: float = 30.0,
    ) -> None:
        self._recorder, self._rate, self._ends_at = recorder, recorder.rate, ends_at
        self.t, self.frames_sent, self._cursor = 0.0, 0, 0
        step = round(self._rate * _CHUNK_S) * 2
        dt = step / (2 * self._rate)
        events: _Schedule = []
        for start_s, item in schedule:
            if isinstance(item, InterruptionFrame):
                events.append((start_s, item))
            else:
                events.extend(
                    (start_s + idx * dt, item[off : off + step])
                    for idx, off in enumerate(range(0, len(item), step))
                )
        self._events = sorted(events, key=lambda item: item[0])

    async def send_frame(self, pcm: bytes) -> float:
        assert len(pcm) == _FRAME_BYTES
        await asyncio.sleep(0)
        self.t += FRAME_SAMPLES / self._rate
        while (
            self._cursor < len(self._events) and self._events[self._cursor][0] <= self.t
        ):
            event_t, item = self._events[self._cursor]
            frame = (
                item
                if isinstance(item, InterruptionFrame)
                else InputAudioRawFrame(item, self._rate, 1)
            )
            self._recorder.received(frame, self._start + event_t)
            self._cursor += 1
        if self.t > self._ends_at:
            raise CallClosed("call closed")
        self.frames_sent += 1
        return self._start + self.t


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
        settings=settings or _settings(wait_for_last_answer=False),
    )


async def _prepare_turns(
    tmp_path: Path,
    turns: list[dict[str, Any]],
    *,
    settings: CallerSettings | None = None,
    tts: Tts | None = None,
) -> ScriptedCaller:
    return await ScriptedCaller.prepare(
        _scenario(turns),
        audio_root=tmp_path,
        settings=settings or _settings(wait_for_last_answer=False),
        tts=tts,
    )


def _fake_tts(pcm: bytes | None = None) -> tuple[list[str], Tts]:
    calls: list[str] = []

    async def tts(text: str) -> bytes:
        calls.append(text)
        return voice(0.6) if pcm is None else pcm

    return calls, tts


async def _run_call(
    caller: ScriptedCaller,
    schedule: _Schedule | None = None,
) -> tuple[FakeCall, dict[str, bytes], list[tuple[float, float]]]:
    rec = Recorder(rate=RATE, start=START)
    call = FakeCall(rec, schedule or [])
    assert await caller.talk(call, rec) == "scenario_end"  # type: ignore[arg-type]
    blobs = rec.close()
    return call, blobs, _speech_spans(blobs["frames.jsonl"])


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
            scenario, audio_root=audio_root, settings=_settings()
        )


async def test_prepare_accepts_short_clip(tmp_path: Path) -> None:
    caller = await _prepare(tmp_path, {"short.wav": voice(0.3)})
    assert isinstance(caller, ScriptedCaller)


_INVALID_BEHAVIOUR_TURNS: dict[str, tuple[list[dict[str, Any]], str]] = {
    "talk_over_after_bot_stops": (
        [_turn("good.wav"), _turn("good.wav", behaviour="talk_over")],
        "turn 2",
    ),
    "hang_up_after_bot_stops": (
        [
            _turn("good.wav"),
            {"behaviour": "hang_up_mid_answer", "start": "after_bot_stops"},
        ],
        "turn 2",
    ),
    "hang_up_not_last": (
        [
            _turn("good.wav"),
            {"behaviour": "hang_up_mid_answer", "start": {"at_s": 2.0}},
            _turn("good.wav"),
        ],
        r"turn [23]",
    ),
    "hang_up_with_audio": (
        [
            _turn("good.wav"),
            _turn(
                "good.wav",
                start={"during_bot_speech_offset_s": 0.5},
                behaviour="hang_up_mid_answer",
            ),
        ],
        "turn 2",
    ),
    "hello_during_bot_speech": (
        [
            _turn("good.wav"),
            _turn(
                "good.wav",
                start={"during_bot_speech_offset_s": 0.5},
                behaviour="hello_after_silence",
            ),
        ],
        "turn 2",
    ),
}


@pytest.mark.parametrize(
    ("turns", "match"),
    [pytest.param(t, m, id=k) for k, (t, m) in _INVALID_BEHAVIOUR_TURNS.items()],
)
async def test_prepare_refuses_invalid_behaviours(
    tmp_path: Path, turns: list[dict[str, Any]], match: str
) -> None:
    _write_wav(tmp_path / "good.wav", voice(0.5))
    scenario = _scenario(turns)
    with pytest.raises(ValueError, match=match):
        await ScriptedCaller.prepare(
            scenario, audio_root=tmp_path, settings=_settings()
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
    caller = await _prepare(
        tmp_path,
        {"line.wav": voice(0.5)},
        settings=_settings(wait_for_last_answer=False),
    )
    assert load_tids
    assert all(tid != loop_tid for tid in load_tids)

    def boom(rate: int) -> Any:
        raise AssertionError(f"talk must not call load_vad({rate})")

    monkeypatch.setattr(scripted, "load_vad", boom)
    monkeypatch.setattr(bot_speech, "load_vad", boom)

    rec = Recorder(rate=RATE, start=START)
    call = FakeCall(rec, [(0.0, voice(0.5))])
    assert await caller.talk(call, rec) == "scenario_end"  # type: ignore[arg-type]
    assert len(_speech_spans(rec.close()["frames.jsonl"])) == 1


async def test_first_line_waits_for_greeting_stop(tmp_path: Path) -> None:
    caller = await _prepare(tmp_path, {"line1.wav": voice(0.5)})
    _, _, spans = await _run_call(caller, [(0.0, voice(1.0))])
    assert len(spans) == 1
    assert spans[0][0] == pytest.approx(1.8, abs=TOL)


async def test_two_lines_wait_for_answer(tmp_path: Path) -> None:
    # Greeting 0.0..1.0 -> line1 ~1.8..2.3 -> answer 3.3..4.3 -> line2 ~5.1.
    caller = await _prepare(
        tmp_path, {"line1.wav": voice(0.5), "line2.wav": voice(0.5)}
    )
    _, _, spans = await _run_call(caller, [(0.0, voice(1.0)), (3.3, voice(1.0))])
    assert len(spans) == 2
    assert spans[0][0] == pytest.approx(1.8, abs=TOL)
    assert spans[1][0] == pytest.approx(5.1, abs=TOL)


class _TimingCase(NamedTuple):
    clips: dict[str, bytes]
    turns: list[dict[str, Any]]
    schedule: _Schedule
    starts: list[float]


_TIMING_CASES: dict[str, _TimingCase] = {
    "old_speech_is_not_treated_as_answer": _TimingCase(
        {"line1.wav": voice(1.0), "line2.wav": voice(0.5)},
        [_turn("line1.wav", start={"at_s": 2.2}), _turn("line2.wav")],
        [(0.5, voice(3.0)), (6.0, voice(1.0))],
        [2.2, 7.8],
    ),
    "reply_inside_our_line_is_not_an_answer": _TimingCase(
        {"line1.wav": voice(2.0), "line2.wav": voice(0.5)},
        [_turn("line1.wav", start={"at_s": 1.0}), _turn("line2.wav")],
        [(1.5, voice(0.5)), (5.0, voice(1.0))],
        [1.0, 6.8],
    ),
    "during_bot_speech_starts_at_offset_plain": _TimingCase(
        {"line1.wav": voice(0.5)},
        [_turn("line1.wav", start={"during_bot_speech_offset_s": 1.0}, behaviour=None)],
        [(0.5, voice(4.0))],
        [1.5],
    ),
    "during_bot_speech_starts_at_offset_talk_over": _TimingCase(
        {"line1.wav": voice(0.5)},
        [
            _turn(
                "line1.wav",
                start={"during_bot_speech_offset_s": 1.0},
                behaviour="talk_over",
            )
        ],
        [(0.5, voice(4.0))],
        [1.5],
    ),
    "during_bot_speech_waits_for_long_enough_utterance": _TimingCase(
        {"line1.wav": voice(0.5)},
        [
            _turn(
                "line1.wav",
                start={"during_bot_speech_offset_s": 1.0},
                behaviour="talk_over",
            )
        ],
        [(0.0, voice(0.6)), (2.5, voice(3.0))],
        [3.5],
    ),
}


@pytest.mark.parametrize(
    "case",
    [pytest.param(case, id=name) for name, case in _TIMING_CASES.items()],
)
async def test_turn_start_timing(tmp_path: Path, case: _TimingCase) -> None:
    caller = await _prepare(tmp_path, case.clips, turns=case.turns)
    _, _, spans = await _run_call(caller, case.schedule)
    assert [s[0] for s in spans] == pytest.approx(case.starts, abs=TOL)


async def test_at_s_future_and_already_past(tmp_path: Path) -> None:
    clip1 = voice(0.6)
    clip2 = voice(1.2)[round(0.6 * RATE) * 2 :]
    caller = await _prepare(
        tmp_path,
        {"line1.wav": clip1, "line2.wav": clip2},
        turns=[
            _turn("line1.wav", start={"at_s": 3.0}),
            _turn("line2.wav", start={"at_s": 1.0}),
        ],
    )
    _, blobs, spans = await _run_call(caller)
    assert spans
    assert spans[0][0] == pytest.approx(3.0, abs=TOL)
    assert spans[-1][1] == pytest.approx(4.2, abs=TOL)
    caller_pcm = _read_wav_pcm(blobs["caller_track.wav"])
    assert clip2 in caller_pcm
    clip2_start_s = caller_pcm.index(clip2) / (2 * RATE)
    assert clip2_start_s == pytest.approx(3.6, abs=TOL)


@pytest.mark.parametrize("wait", [True, False], ids=["wait", "no_wait"])
async def test_wait_for_last_answer(tmp_path: Path, wait: bool) -> None:
    # Greeting 0.0..0.5 -> line1 ~1.3..1.8 -> answer 3.0..3.8 -> stop ~4.6.
    caller = await _prepare(
        tmp_path,
        {"line1.wav": voice(0.5)},
        settings=_settings(wait_for_last_answer=wait),
    )
    call, _, _ = await _run_call(caller, [(0.0, voice(0.5)), (3.0, voice(0.8))])
    expected_end = 4.6 if wait else 1.8
    assert call.t == pytest.approx(expected_end, abs=TOL)


async def test_silent_agent_keeps_sending_until_closed(tmp_path: Path) -> None:
    caller = await _prepare(tmp_path, {"line1.wav": voice(0.5)})
    rec = Recorder(rate=RATE, start=START)
    call = FakeCall(rec, [], ends_at=2.0)
    with pytest.raises(CallClosed):
        await caller.talk(call, rec)  # type: ignore[arg-type]
    assert call.frames_sent > 0
    assert _speech_spans(rec.close()["frames.jsonl"]) == []


async def test_padded_clip_marks_inner_speech_and_preserves_bytes(
    tmp_path: Path,
) -> None:
    pad = b"\x00" * (round(0.5 * RATE) * 2)
    clip_pcm = pad + voice(0.8) + pad
    caller = await _prepare(
        tmp_path,
        {"padded.wav": clip_pcm},
        turns=[_turn("padded.wav", start={"at_s": 1.0})],
    )
    _, blobs, spans = await _run_call(caller)
    assert len(spans) == 1
    assert spans[0][0] == pytest.approx(1.5, abs=TOL)
    assert spans[0][1] == pytest.approx(2.3, abs=TOL)
    caller_pcm = _read_wav_pcm(blobs["caller_track.wav"])
    assert clip_pcm in caller_pcm
    assert caller_pcm.index(clip_pcm) / (2 * RATE) == pytest.approx(1.0, abs=TOL)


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


async def test_parallel_callers_follow_own_stop_gap(tmp_path: Path) -> None:
    clip, sched = {"line1.wav": voice(0.5)}, [(0.0, voice(0.8))]
    fast_s = _settings(gap=0.4, wait_for_last_answer=False)
    slow_s = _settings(gap=1.5, wait_for_last_answer=False)
    fast_c, slow_c = await asyncio.gather(
        _prepare(tmp_path / "fast", clip, settings=fast_s),
        _prepare(tmp_path / "slow", clip, settings=slow_s),
    )
    (_, _, fast), (_, _, slow) = await asyncio.gather(
        _run_call(fast_c, sched),
        _run_call(slow_c, sched),
    )
    assert fast[0][0] == pytest.approx(1.2, abs=TOL)
    assert slow[0][0] == pytest.approx(2.3, abs=TOL)


async def test_recorder_rate_mismatch_raises(tmp_path: Path) -> None:
    caller = await _prepare(tmp_path, {"line1.wav": voice(0.5)})
    rec = Recorder(rate=8000, start=START)
    with pytest.raises(ValueError):
        await caller.talk(FakeCall(rec, []), rec)  # type: ignore[arg-type]


async def test_place_call_realtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVAL_ORG_ID", "eval_org")
    _write_wav(tmp_path / "line1.wav", voice(0.6))
    _write_wav(tmp_path / "line2.wav", voice(0.6))
    scenario = _scenario([_turn("line1.wav"), _turn("line2.wav")], max_duration_s=15.0)
    caller = await ScriptedCaller.prepare(
        scenario, audio_root=tmp_path, settings=_settings()
    )
    behaviour = MockBehaviour(
        greeting=voice(0.6),
        reply=voice(0.8),
        reply_delays_s=(0.5,),
        pace=2.0,
    )
    async with MockTarget(behaviour=behaviour) as mock:
        target, setup, _ = make_setup(ws_base(mock), SetupOpts(greeting_timeout_s=3))
        result = await place_call(
            scenario, target, RUN_ID, "clean", None, caller=caller, setup=setup
        )

    assert (result.status, result.end_reason) == ("valid", "scenario_end")
    assert_saved_files(setup.store, result)
    spans = _speech_spans(setup.store.get_file(result.files["frames.jsonl"]))
    assert len(spans) == 2

    assert len(mock.calls) == 1
    mock_call = mock.calls[0]
    assert len(mock_call.spoken) >= 2
    reply = mock_call.spoken[1]
    second_loud = next(
        a for a in mock_call.audio if a.t >= reply.start and _is_loud(a.pcm)
    )
    assert second_loud.t - reply.end == pytest.approx(0.8, abs=0.2)


async def test_talk_over_twice_counts_from_last_line_end(tmp_path: Path) -> None:
    turns = [
        _turn(
            "line1.wav",
            start={"during_bot_speech_offset_s": 1.0},
            behaviour="talk_over",
        ),
        _turn(
            "line2.wav",
            start={"during_bot_speech_offset_s": 1.0},
            behaviour="talk_over",
        ),
    ]
    caller = await _prepare(
        tmp_path, {"line1.wav": voice(0.5), "line2.wav": voice(0.5)}, turns=turns
    )
    _, _, spans = await _run_call(caller, [(0.0, voice(8.0))])
    assert len(spans) == 2
    assert spans[0][0] == pytest.approx(1.0, abs=TOL)
    assert spans[1][0] == pytest.approx(2.5, abs=TOL)


async def test_during_bot_speech_silent_agent_waits_until_closed(
    tmp_path: Path,
) -> None:
    turn = _turn(
        "line1.wav", start={"during_bot_speech_offset_s": 1.0}, behaviour="talk_over"
    )
    caller = await _prepare(tmp_path, {"line1.wav": voice(0.5)}, turns=[turn])
    rec = Recorder(rate=RATE, start=START)
    call = FakeCall(rec, [], ends_at=2.0)
    with pytest.raises(CallClosed):
        await caller.talk(call, rec)  # type: ignore[arg-type]
    assert call.frames_sent > 0
    assert _speech_spans(rec.close()["frames.jsonl"]) == []


@pytest.mark.parametrize(
    ("start", "expected_end"),
    [({"during_bot_speech_offset_s": 1.0}, 2.5), ({"at_s": 2.0}, 2.0)],
    ids=["during", "at_s"],
)
async def test_hang_up_mid_answer_ends_call_without_waiting(
    tmp_path: Path, start: dict[str, float], expected_end: float
) -> None:
    turns = [
        _turn("line1.wav", start={"at_s": 0.2}),
        {"behaviour": "hang_up_mid_answer", "start": start},
    ]
    caller = await _prepare(
        tmp_path,
        {"line1.wav": voice(0.5)},
        turns=turns,
        settings=_settings(wait_for_last_answer=True),
    )
    call, _, spans = await _run_call(caller, [(1.5, voice(4.0))])
    assert call.t == pytest.approx(expected_end, abs=TOL)
    assert len(spans) == 1


async def test_place_call_talk_over_and_hang_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVAL_ORG_ID", "eval_org")
    _write_wav(tmp_path / "line1.wav", voice(0.6))
    turns = [
        _turn(
            "line1.wav",
            start={"during_bot_speech_offset_s": 1.0},
            behaviour="talk_over",
        ),
        {
            "behaviour": "hang_up_mid_answer",
            "start": {"during_bot_speech_offset_s": 0.4},
        },
    ]
    scenario = _scenario(turns, max_duration_s=15.0)
    caller = await ScriptedCaller.prepare(
        scenario, audio_root=tmp_path, settings=_settings()
    )
    behaviour = MockBehaviour(
        greeting=voice(3.0),
        pace=2.0,
        stop_delay_s=0.3,
        reply=voice(1.0),
        reply_delays_s=(0.5,),
    )
    async with MockTarget(behaviour=behaviour) as mock:
        target, setup, _ = make_setup(ws_base(mock), SetupOpts(greeting_timeout_s=3))
        result = await place_call(
            scenario, target, RUN_ID, "clean", None, caller=caller, setup=setup
        )
    call_end = time.monotonic()

    assert (result.status, result.end_reason) == ("valid", "scenario_end")
    assert_saved_files(setup.store, result)
    assert len(mock.calls) == 1
    mock_call = mock.calls[0]
    assert len(mock_call.spoken) >= 2
    greeting, reply = mock_call.spoken[0], mock_call.spoken[1]
    assert greeting.end - greeting.start == pytest.approx(1.3, abs=0.25)
    assert reply.end - reply.start < 0.9 or call_end < reply.end


async def test_repeat_previous_replays_exact_bytes_and_chains(tmp_path: Path) -> None:
    clip = voice(0.6)
    turns = [
        _turn("line1.wav"),
        {"behaviour": "repeat_previous", "start": "after_bot_stops"},
        {"behaviour": "repeat_previous", "start": "after_bot_stops"},
    ]
    caller = await _prepare(tmp_path, {"line1.wav": clip}, turns=turns)
    sched = [(0.0, voice(0.5)), (2.5, voice(0.8)), (5.3, voice(0.8))]
    _, blobs, spans = await _run_call(caller, sched)
    assert [s[0] for s in spans] == pytest.approx([1.3, 4.1, 6.9], abs=TOL)
    assert _read_wav_pcm(blobs["caller_track.wav"]).count(clip) == 3


async def test_repeat_previous_with_own_clip_plays_own_clip(tmp_path: Path) -> None:
    clip1 = voice(0.6)
    clip2 = voice(1.2)[round(0.6 * RATE) * 2 :]
    turns = [_turn("line1.wav"), _turn("line2.wav", behaviour="repeat_previous")]
    caller = await _prepare(
        tmp_path, {"line1.wav": clip1, "line2.wav": clip2}, turns=turns
    )
    _, blobs, spans = await _run_call(caller, [(0.0, voice(0.5)), (2.5, voice(0.8))])
    assert [s[0] for s in spans] == pytest.approx([1.3, 4.1], abs=TOL)
    caller_pcm = _read_wav_pcm(blobs["caller_track.wav"])
    assert caller_pcm.count(clip1) == 1
    assert caller_pcm.count(clip2) == 1


@pytest.mark.parametrize(
    ("schedule", "expected_hello"),
    [
        ([(0.0, voice(0.6)), (2.6, voice(1.0))], 5.6),
        ([(0.0, voice(0.6))], 4.0),
        ([(0.0, voice(0.6)), (2.6, voice(1.0)), (4.8, voice(0.8))], 7.6),
    ],
    ids=["after_answer", "no_answer", "resets_on_new_speech"],
)
async def test_hello_after_silence_timing(
    tmp_path: Path, schedule: _Schedule, expected_hello: float
) -> None:
    turns = [_turn("line1.wav"), _turn("hello.wav", behaviour="hello_after_silence")]
    caller = await _prepare(
        tmp_path,
        {"line1.wav": voice(0.6), "hello.wav": voice(0.6)},
        turns=turns,
        settings=_settings(
            gap=0.8, hello_after_silence_s=2.0, wait_for_last_answer=False
        ),
    )
    _, _, spans = await _run_call(caller, schedule)
    assert [s[0] for s in spans] == pytest.approx([1.4, expected_hello], abs=TOL)


@pytest.mark.parametrize(
    ("turn", "expected_calls"),
    [
        ({"behaviour": "hello_after_silence", "start": "after_bot_stops"}, ["ऐकू येतंय?"]),
        (
            {
                "text": "कोणी आहे का?",
                "behaviour": "hello_after_silence",
                "start": "after_bot_stops",
            },
            ["कोणी आहे का?"],
        ),
        (_turn("hello.wav", behaviour="hello_after_silence"), []),
    ],
    ids=["default_hello_text", "own_text", "own_clip"],
)
async def test_hello_after_silence_source(
    tmp_path: Path, turn: dict[str, Any], expected_calls: list[str]
) -> None:
    _write_wav(tmp_path / "hello.wav", voice(0.6))
    calls, tts = _fake_tts()
    caller = await _prepare_turns(
        tmp_path,
        [turn],
        settings=_settings(
            hello_after_silence_s=1.0,
            hello_text="ऐकू येतंय?",
            wait_for_last_answer=False,
        ),
        tts=tts,
    )
    assert calls == expected_calls
    _, _, spans = await _run_call(caller, [(0.0, voice(0.5))])
    assert len(spans) == 1


async def test_text_turn_uses_tts_once_per_unique_text_in_prepare(
    tmp_path: Path,
) -> None:
    tts_pcm = voice(0.6)
    calls: list[str] = []
    prepared = False

    async def tts(text: str) -> bytes:
        assert not prepared, "tts must not be called during talk"
        calls.append(text)
        return tts_pcm

    text = "माझ्या पिकावर कीड आहे"
    turns = [
        {"text": text, "start": "after_bot_stops"},
        {"text": text, "start": "after_bot_stops"},
    ]
    caller = await _prepare_turns(tmp_path, turns, tts=tts)
    prepared = True
    assert calls == [text]

    _, blobs, spans = await _run_call(caller, [(0.0, voice(0.5)), (2.5, voice(0.8))])
    assert len(spans) == 2
    assert _read_wav_pcm(blobs["caller_track.wav"]).count(tts_pcm) == 2


@pytest.mark.parametrize(
    ("turn2", "tts_pcm", "match"),
    [
        ({"text": "hello", "start": "after_bot_stops"}, None, "turn 2"),
        (
            {"behaviour": "hello_after_silence", "start": "after_bot_stops"},
            None,
            "turn 2",
        ),
        (
            {"text": "hello", "start": "after_bot_stops"},
            b"\x00" * (RATE * 2),
            r"turn 2.*no speech",
        ),
        ({"text": "hello", "start": "after_bot_stops"}, voice(0.5)[:-1], "turn 2"),
        ({"text": "hello", "start": "after_bot_stops"}, b"", "turn 2"),
    ],
    ids=[
        "text_without_tts",
        "hello_without_tts",
        "tts_silence",
        "tts_odd_bytes",
        "tts_empty",
    ],
)
async def test_prepare_refuses_bad_tts_and_hello(
    tmp_path: Path, turn2: dict[str, Any], tts_pcm: bytes | None, match: str
) -> None:
    _write_wav(tmp_path / "good.wav", voice(0.5))
    tts = None if tts_pcm is None else _fake_tts(tts_pcm)[1]
    with pytest.raises(ValueError, match=match):
        await _prepare_turns(tmp_path, [_turn("good.wav"), turn2], tts=tts)


async def test_prepare_wraps_tts_runtime_error_without_leaking_text(
    tmp_path: Path,
) -> None:
    _write_wav(tmp_path / "good.wav", voice(0.5))

    async def boom(_text: str) -> bytes:
        raise RuntimeError("secret text here")

    turns = [
        _turn("good.wav"),
        {"text": "private farmer query", "start": "after_bot_stops"},
    ]
    with pytest.raises(RuntimeError) as exc_info:
        await _prepare_turns(tmp_path, turns, tts=boom)
    msg = str(exc_info.value)
    assert "turn 2" in msg
    assert "RuntimeError" in msg
    assert "secret text here" not in msg
    assert "private farmer query" not in msg


async def test_parallel_callers_follow_own_hello_silence(tmp_path: Path) -> None:
    clips = {"line1.wav": voice(0.5), "hello.wav": voice(0.5)}
    turns = [_turn("line1.wav"), _turn("hello.wav", behaviour="hello_after_silence")]
    sched = [(0.0, voice(0.6))]
    fast_s = _settings(hello_after_silence_s=1.0, wait_for_last_answer=False)
    slow_s = _settings(hello_after_silence_s=2.5, wait_for_last_answer=False)
    fast_c, slow_c = await asyncio.gather(
        _prepare(tmp_path / "fast", clips, turns=turns, settings=fast_s),
        _prepare(tmp_path / "slow", clips, turns=turns, settings=slow_s),
    )
    (_, _, fast), (_, _, slow) = await asyncio.gather(
        _run_call(fast_c, sched),
        _run_call(slow_c, sched),
    )
    assert fast[1][0] == pytest.approx(2.9, abs=TOL)
    assert slow[1][0] == pytest.approx(4.4, abs=TOL)


async def test_place_call_text_repeat_and_hello(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVAL_ORG_ID", "eval_org")
    _, tts = _fake_tts(voice(0.6))
    turns = [
        {"text": "माझ्या पिकावर कीड आहे", "start": "after_bot_stops"},
        {"behaviour": "repeat_previous", "start": "after_bot_stops"},
        {"behaviour": "hello_after_silence", "start": "after_bot_stops"},
    ]
    scenario = _scenario(turns, max_duration_s=20.0)
    caller = await ScriptedCaller.prepare(
        scenario,
        audio_root=tmp_path,
        settings=_settings(hello_after_silence_s=1.5),
        tts=tts,
    )
    behaviour = MockBehaviour(
        greeting=voice(0.6),
        reply=voice(0.6),
        reply_delays_s=(0.4,),
    )
    async with MockTarget(behaviour=behaviour) as mock:
        target, setup, _ = make_setup(ws_base(mock), SetupOpts(greeting_timeout_s=3))
        result = await place_call(
            scenario, target, RUN_ID, "clean", None, caller=caller, setup=setup
        )

    assert (result.status, result.end_reason) == ("valid", "scenario_end")
    assert_saved_files(setup.store, result)
    spans = _speech_spans(setup.store.get_file(result.files["frames.jsonl"]))
    assert len(spans) == 3

    assert len(mock.calls) == 1
    mock_call = mock.calls[0]
    assert len(mock_call.spoken) >= 3
    second_reply = mock_call.spoken[2]
    third_loud = next(
        a for a in mock_call.audio if a.t >= second_reply.start and _is_loud(a.pcm)
    )
    assert third_loud.t - second_reply.end == pytest.approx(1.5, abs=0.25)
