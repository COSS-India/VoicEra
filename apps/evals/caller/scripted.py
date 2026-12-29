"""Scripted caller: plays pre-recorded scenario clips in order."""

from __future__ import annotations

import asyncio
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Self

from pipecat.audio.vad.silero import SileroVADAnalyzer

from apps.evals.caller.bot_speech import BotSpeech, is_speech, load_vad
from apps.evals.caller.client import FRAME_SAMPLES, CallConnection, split_frames
from apps.evals.caller.recorder import Recorder
from apps.evals.common.config import CallerSettings
from apps.evals.contracts import Scenario
from apps.evals.contracts.scenario import AtTime, ScenarioTurn

_FRAME_BYTES = FRAME_SAMPLES * 2
_SILENCE = b"\x00" * _FRAME_BYTES
_Start = Literal["after_bot_stops"] | AtTime


@dataclass(frozen=True)
class _Line:
    frames: list[bytes]
    first: int
    last: int
    start: _Start


@dataclass
class _Call:
    connection: CallConnection
    recorder: Recorder
    bot: BotSpeech
    now: float = 0.0
    asked_from: float = 0.0
    asked_to: float = 0.0

    async def send(self, pcm: bytes, *, speech: bool) -> float:
        t = await self.connection.send_frame(pcm)
        self.recorder.sent(pcm, t, speech=speech)
        self.bot.update()
        self.now = self.recorder.seconds(t)
        return self.now

    def _due(self, start: _Start) -> bool:
        if isinstance(start, AtTime):
            return self.now >= start.at_s
        return self.bot.stopped(
            self.now, asked_from=self.asked_from, asked_to=self.asked_to
        )

    async def wait(self, start: _Start) -> None:
        while not self._due(start):
            await self.send(_SILENCE, speech=False)

    async def play(self, line: _Line) -> None:
        frame_s = FRAME_SAMPLES / self.recorder.rate
        for idx, pcm in enumerate(line.frames):
            t = await self.send(pcm, speech=line.first <= idx <= line.last)
            if idx == line.first:
                self.asked_from = t
            if idx == line.last:
                self.asked_to = t + frame_s


def _read_wav(path: Path, rate: int) -> bytes:
    try:
        with wave.open(str(path), "rb") as wav:
            ch, width, hz = wav.getnchannels(), wav.getsampwidth(), wav.getframerate()
            pcm = wav.readframes(wav.getnframes())
    except (wave.Error, EOFError, OSError) as exc:
        raise ValueError("not a WAV file") from exc
    if (ch, width, hz) != (1, 2, rate):
        raise ValueError(
            f"needs 16-bit mono at {rate} Hz, got {width * 8}-bit {ch} ch at {hz} Hz"
        )
    return pcm


def _read_clip(audio_root: Path, audio: str, rate: int) -> bytes:
    root = audio_root.resolve()
    path = (root / audio).resolve()
    if not path.is_relative_to(root):
        raise ValueError("clip outside the audio folder")
    if not path.is_file():
        raise ValueError("clip not found")
    return _read_wav(path, rate)


def _speech_bounds(
    frames: list[bytes], vad: SileroVADAnalyzer, confidence: float
) -> tuple[int, int]:
    win_bytes = vad.num_frames_required() * 2
    padded = b"".join(frames)
    hits = [
        pos // _FRAME_BYTES
        for pos in range(0, len(padded), win_bytes)
        if is_speech(vad, padded[pos : pos + win_bytes], confidence)
    ]
    if not hits:
        raise ValueError("clip has no speech")
    return hits[0], hits[-1]


def _validate_turn(turn: ScenarioTurn) -> tuple[str, _Start]:
    if turn.behaviour is not None:
        raise ValueError(f"behaviour {turn.behaviour!r} is not supported")
    if turn.audio is None:
        raise ValueError("text turns are not supported")
    if isinstance(turn.start, AtTime) or turn.start == "after_bot_stops":
        return turn.audio, turn.start
    raise ValueError("during_bot_speech is not supported")


def _prepare_sync(
    scenario: Scenario, audio_root: Path, rate: int, settings: CallerSettings
) -> tuple[list[_Line], SileroVADAnalyzer]:
    conf = settings.bot_speech_confidence
    lines: list[_Line] = []
    for n, turn in enumerate(scenario.turns, 1):
        try:
            audio, start = _validate_turn(turn)
            frames = split_frames(_read_clip(audio_root, audio, rate))
            # Silero keeps RNN state across windows; use a fresh detector per clip.
            first, last = _speech_bounds(frames, load_vad(rate), conf)
        except ValueError as exc:
            raise ValueError(f"turn {n}: {exc}") from exc
        lines.append(_Line(frames, first, last, start))
    return lines, load_vad(rate)


@dataclass
class ScriptedCaller:
    """Plays pre-recorded clips for a scripted scenario."""

    _lines: list[_Line]
    _rate: int
    _settings: CallerSettings
    _vad: SileroVADAnalyzer

    @classmethod
    async def prepare(
        cls,
        scenario: Scenario,
        *,
        audio_root: Path,
        rate: int,
        settings: CallerSettings,
    ) -> Self:
        """Load VAD and scenario clips before the call starts.

        Create one caller per call. Raises ``ValueError`` on a bad script.
        """
        lines, vad = await asyncio.to_thread(
            _prepare_sync, scenario, audio_root, rate, settings
        )
        return cls(lines, rate, settings, vad)

    async def talk(self, connection: CallConnection, recorder: Recorder) -> str:
        """Play scenario turns over ``connection`` and record them on ``recorder``."""
        if recorder.rate != self._rate:
            raise ValueError(f"recorder rate {recorder.rate} != {self._rate}")
        bot = BotSpeech(recorder, self._settings, self._vad)
        call = _Call(connection, recorder, bot)
        for line in self._lines:
            await call.wait(line.start)
            await call.play(line)
        if self._settings.wait_for_last_answer:
            await call.wait("after_bot_stops")
        return "scenario_end"
