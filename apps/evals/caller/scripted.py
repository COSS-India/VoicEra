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
from apps.evals.contracts.scenario import AtTime, DuringBotSpeech, ScenarioTurn

_FRAME_BYTES = FRAME_SAMPLES * 2
_SILENCE = b"\x00" * _FRAME_BYTES
_WHILE_SPEAKING = ("talk_over", "hang_up_mid_answer")
_Start = Literal["after_bot_stops"] | AtTime | DuringBotSpeech


@dataclass(frozen=True)
class _Line:
    frames: list[bytes]
    first: int
    last: int
    start: _Start
    hang_up: bool = False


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
        if isinstance(start, DuringBotSpeech):
            spoke = self.bot.speaking_for(self.now, since=self.asked_to)
            return spoke is not None and spoke >= start.during_bot_speech_offset_s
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


def _refusal(turn: ScenarioTurn, *, is_last: bool) -> str | None:
    hang_up = turn.behaviour == "hang_up_mid_answer"
    has_line = (turn.audio, turn.text) != (None, None)
    checks = (
        (
            turn.start == "after_bot_stops" and turn.behaviour in _WHILE_SPEAKING,
            f"{turn.behaviour} cannot use after_bot_stops",
        ),
        (hang_up and has_line, "hang_up_mid_answer takes no audio or text"),
        (hang_up and not is_last, "hang_up_mid_answer must be the last turn"),
        (
            turn.behaviour not in (None, *_WHILE_SPEAKING),
            f"behaviour {turn.behaviour!r} is not supported",
        ),
        ((hang_up, turn.audio) == (False, None), "text turns are not supported"),
    )
    return next((msg for bad, msg in checks if bad), None)


def _prepare_line(
    turn: ScenarioTurn, audio_root: Path, rate: int, conf: float
) -> _Line:
    if turn.audio is None:
        return _Line([], 0, 0, turn.start, hang_up=True)
    frames = split_frames(_read_clip(audio_root, turn.audio, rate))
    # Silero keeps RNN state across windows; use a fresh detector per clip.
    first, last = _speech_bounds(frames, load_vad(rate), conf)
    return _Line(frames, first, last, turn.start)


def _prepare_sync(
    scenario: Scenario, audio_root: Path, rate: int, settings: CallerSettings
) -> tuple[list[_Line], SileroVADAnalyzer]:
    conf = settings.bot_speech_confidence
    last_idx = len(scenario.turns)
    lines: list[_Line] = []
    for n, turn in enumerate(scenario.turns, 1):
        if msg := _refusal(turn, is_last=n == last_idx):
            raise ValueError(f"turn {n}: {msg}")
        try:
            lines.append(_prepare_line(turn, audio_root, rate, conf))
        except ValueError as exc:
            raise ValueError(f"turn {n}: {exc}") from exc
    return lines, load_vad(rate)


@dataclass
class ScriptedCaller:
    """Plays pre-recorded clips for a scripted scenario.

    Supports ``talk_over`` and ``hang_up_mid_answer`` behaviours.
    """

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
            if line.hang_up:
                return "scenario_end"
            await call.play(line)
        if self._settings.wait_for_last_answer:
            await call.wait("after_bot_stops")
        return "scenario_end"
