"""Demo: our scripted caller talks to the mock agent. Free: no login, network or credit.

Run from the repo root:  make evals-demo [CASE=normal|talk-over|ignored|too-short]
"""

from __future__ import annotations

import asyncio
import io
import os
import shutil
import subprocess
import sys
import tempfile
import wave
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from apps.evals.calibration.mock_target import MockBehaviour, MockTarget
from apps.evals.caller.place_call import place_call
from apps.evals.caller.scripted import ScriptedCaller
from apps.evals.common.config import load_config
from apps.evals.contracts import Scenario, TestCall

# The tests' fake storage keeps the demo offline.
from apps.evals.tests.caller.place_call_helpers import (
    RATE,
    RUN_ID,
    SetupOpts,
    load_scenario,
    make_setup,
    ws_base,
)
from apps.evals.tests.caller.voice import voice

CASES = ("normal", "talk-over", "ignored", "too-short")
Voice = Callable[[str], bytes]  # text -> 16-bit mono PCM at 16 kHz

_LONG = "Hello, this is the demo agent. I like to talk for a long time, so please feel free to interrupt me."
_QUESTION = "How do I reset my card PIN?"
_WAIT = "Wait, I have another question."
_MSGS = ("bot-started-speaking", "bot-stopped-speaking")

WANT: dict[str, tuple[str, str, str | None]] = {
    "normal": ("valid", "scenario_end", None),
    "talk-over": ("valid", "scenario_end", None),
    "ignored": ("valid", "scenario_end", None),
    "too-short": (
        "invalid",
        "error",
        "the answer ended before the planned interruption",
    ),
}


@dataclass(frozen=True)
class Story:
    turns: list[dict[str, Any]]
    behaviour: MockBehaviour


def _turn(text: str) -> dict[str, Any]:
    return {"text": text, "start": "after_bot_stops"}


def _talk_over(offset_s: float) -> dict[str, Any]:
    return {
        "text": _WAIT,
        "start": {"during_bot_speech_offset_s": offset_s},
        "behaviour": "talk_over",
    }


def _story(name: str, speak: Voice) -> Story:
    short = speak("Hello, how can I help you?")
    if name == "normal":
        beh = MockBehaviour(
            greeting=short,
            reply=speak("Open the app and choose reset PIN."),
            reply_delays_s=(1.0,),
            messages=_MSGS,
        )
        return Story([_turn(_QUESTION), _turn("What should I do first?")], beh)
    if name == "talk-over":
        beh = MockBehaviour(
            greeting=short,
            reply=speak(_LONG),
            reply_delays_s=(1.0,),
            stop_delay_s=0.4,
            messages=_MSGS,
        )
        return Story([_turn(_QUESTION), _talk_over(1.0)], beh)
    if name == "ignored":
        greeting = speak(_LONG)
        # First answer starts 1 s after the greeting ends.
        first_delay = max(0.5, len(greeting) / 32000 - len(speak(_WAIT)) / 32000)
        beh = MockBehaviour(
            greeting=greeting,
            reply=speak("Open the app and choose reset PIN."),
            reply_delays_s=(first_delay, 1.0),
            stop_delay_s=None,
            messages=_MSGS,
        )
        return Story([_talk_over(1.0), _turn(_QUESTION)], beh)
    beh = MockBehaviour(
        greeting=short,
        reply=speak("Yes, of course."),
        reply_delays_s=(1.0,),
        messages=_MSGS,
    )
    return Story([_turn(_QUESTION), _talk_over(3.0)], beh)


def _wav_pcm(data: bytes) -> np.ndarray:
    with wave.open(io.BytesIO(data), "rb") as wav:
        return np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")


def _write_stereo(path: Path, left: np.ndarray, right: np.ndarray) -> None:
    stereo = np.column_stack((left, right)).astype("<i2")
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(2)
        wav.setsampwidth(2)
        wav.setframerate(RATE)
        wav.writeframes(stereo.tobytes())


def _bar(pcm: np.ndarray, char: str) -> str:
    step = RATE // 4
    loud = np.abs(pcm.astype(np.int32))
    return "".join(
        char if loud[i : i + step].max() > 327 else " "
        for i in range(0, len(loud), step)
    )


def _plain_voice(text: str) -> bytes:
    return voice(0.06 * len(text))


def _mac_voice(text: str) -> bytes:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "line.wav"
        subprocess.run(
            ["say", "-o", str(path), "--data-format=LEI16@16000", text], check=True
        )
        with wave.open(str(path), "rb") as wav:
            return wav.readframes(wav.getnframes())


async def play(name: str, out: Path, speak: Voice) -> TestCall:
    story = await asyncio.to_thread(_story, name, speak)
    base = load_scenario().model_dump(mode="json")
    scenario = Scenario.model_validate(
        base
        | {
            "id": f"demo-{name}",
            "caller_mode": "scripted",
            "turns": story.turns,
            "max_duration_s": 60,
        }
    )

    async def tts(text: str) -> bytes:
        return await asyncio.to_thread(speak, text)

    caller = await ScriptedCaller.prepare(
        scenario, audio_root=out, settings=load_config().thresholds.caller, tts=tts
    )
    async with MockTarget(behaviour=story.behaviour) as mock:
        target, setup, _ = make_setup(ws_base(mock), SetupOpts(greeting_timeout_s=5.0))
        call = await place_call(
            scenario, target, RUN_ID, "clean", None, caller=caller, setup=setup
        )
    caller_pcm = _wav_pcm(setup.store.get_file(call.files["caller_track.wav"]))
    bot_pcm = _wav_pcm(setup.store.get_file(call.files["bot_track.wav"]))
    _write_stereo(out / f"{name}.wav", caller_pcm, bot_pcm)
    print(f"{name}\n  agent  {_bar(bot_pcm, '█')}\n  us     {_bar(caller_pcm, '▓')}")
    return call


async def _run_all(names: list[str], out: Path, speak: Voice) -> list[TestCall]:
    return list(await asyncio.gather(*(play(name, out, speak) for name in names)))


def _report(name: str, call: TestCall, path: Path) -> bool:
    err = f": {call.error}" if call.error else ""
    print(f"{name}: {call.status}, {call.end_reason}{err}   listen: {path}")
    if (call.status, call.end_reason, call.error) != WANT[name]:
        print(f"  UNEXPECTED, wanted {WANT[name]}")
        return False
    return True


def main(argv: list[str], out: Path | None = None, speak: Voice | None = None) -> int:
    os.environ.setdefault("EVAL_ORG_ID", "demo")
    names = [arg for arg in argv if arg] or list(CASES)
    bad = [name for name in names if name not in WANT]
    if bad:
        print(
            f"unknown CASE {bad[0]!r}; use one of: {', '.join(CASES)}", file=sys.stderr
        )
        return 2
    out_dir = out or Path(tempfile.mkdtemp(prefix="evals-demo-"))
    voice_fn = speak or (_mac_voice if shutil.which("say") else _plain_voice)
    calls = asyncio.run(_run_all(names, out_dir, voice_fn))
    ok = [
        _report(name, call, out_dir / f"{name}.wav")
        for name, call in zip(names, calls, strict=True)
    ]
    return int(not all(ok))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
