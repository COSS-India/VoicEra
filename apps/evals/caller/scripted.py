"""Scripted caller: plays pre-recorded scenario clips in order."""

from __future__ import annotations

import asyncio
import wave
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal, Self

from pipecat.audio.vad.silero import SileroVADAnalyzer

from apps.evals.caller.bot_speech import BotSpeech, is_speech, load_vad
from apps.evals.caller.client import (
    FRAME_SAMPLES,
    CallConnection,
    CannotPlayLine,
    split_frames,
)
from apps.evals.caller.recorder import Recorder
from apps.evals.caller.turn_model import TurnModel
from apps.evals.common.config import CallerSettings
from apps.evals.contracts import Scenario
from apps.evals.contracts.scenario import AtTime, DuringBotSpeech, ScenarioTurn
from apps.runtime.constants import websocket_sample_rate

_FRAME_BYTES = FRAME_SAMPLES * 2
_SILENCE = b"\x00" * _FRAME_BYTES
_WHILE_SPEAKING = ("talk_over", "hang_up_mid_answer")
Tts = Callable[[str], Awaitable[bytes]]


@dataclass(frozen=True)
class _Quiet:
    seconds: float


_Start = Literal["after_bot_stops"] | AtTime | DuringBotSpeech | _Quiet


@dataclass(frozen=True)
class _Line:
    frames: list[bytes]
    first: int
    last: int
    start: _Start
    hang_up: bool = False


@dataclass(frozen=True)
class _Prep:
    audio_root: Path
    rate: int
    settings: CallerSettings
    spoken: dict[str, bytes]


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

    def _spoke_long_enough(self, offset_s: float) -> bool:
        spoke = self.bot.speaking_for(self.now, since=self.asked_to)
        return spoke is not None and spoke >= offset_s

    def _due(self, start: _Start) -> bool:
        if isinstance(start, AtTime):
            return self.now >= start.at_s
        if isinstance(start, DuringBotSpeech):
            return self._spoke_long_enough(start.during_bot_speech_offset_s)
        if isinstance(start, _Quiet):
            return self.bot.quiet_for(self.now, since=self.asked_to) >= start.seconds
        return self.bot.stopped(
            self.now, asked_from=self.asked_from, asked_to=self.asked_to
        )

    async def wait(self, start: _Start) -> None:
        while not self._due(start):
            if isinstance(start, DuringBotSpeech) and self.bot.answer_over(
                self.now, asked_from=self.asked_from, asked_to=self.asked_to
            ):
                raise CannotPlayLine("the answer ended before the planned interruption")
            await self.send(_SILENCE, speech=False)

    async def play(self, line: _Line) -> None:
        frame_s = FRAME_SAMPLES / self.recorder.rate
        for idx, pcm in enumerate(line.frames):
            t = await self.send(pcm, speech=line.first <= idx <= line.last)
            if idx == line.first:
                self.asked_from = t
                self.bot.we_spoke(t)
            if idx == line.last:
                self.asked_to = t + frame_s

    async def run(self, lines: list[_Line], *, wait_for_last: bool) -> None:
        for line in lines:
            await self.wait(line.start)
            if line.hang_up:
                return
            await self.play(line)
        if wait_for_last:
            await self.wait("after_bot_stops")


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


def _turn_text(turn: ScenarioTurn, settings: CallerSettings) -> str | None:
    if turn.text is not None:
        return turn.text
    if turn.behaviour == "hello_after_silence" and turn.audio is None:
        return settings.hello_text
    return None


def _turn_start(turn: ScenarioTurn, settings: CallerSettings) -> _Start:
    if turn.behaviour == "hello_after_silence" and turn.start == "after_bot_stops":
        return _Quiet(settings.hello_after_silence_s)
    return turn.start


def _refusal(turn: ScenarioTurn, *, is_last: bool, missing_tts: bool) -> str | None:
    hang_up = turn.behaviour == "hang_up_mid_answer"
    has_line = (turn.audio, turn.text) != (None, None)
    checks = (
        (
            turn.start == "after_bot_stops" and turn.behaviour in _WHILE_SPEAKING,
            f"{turn.behaviour} cannot use after_bot_stops",
        ),
        (
            turn.behaviour == "hello_after_silence"
            and isinstance(turn.start, DuringBotSpeech),
            "hello_after_silence cannot wait while the agent speaks",
        ),
        (hang_up and has_line, "hang_up_mid_answer takes no audio or text"),
        (hang_up and not is_last, "hang_up_mid_answer must be the last turn"),
        (missing_tts, "text needs a text-to-speech function"),
    )
    return next((msg for bad, msg in checks if bad), None)


def _check_script(
    scenario: Scenario, settings: CallerSettings, *, has_tts: bool
) -> list[str | None]:
    last_idx = len(scenario.turns)
    texts: list[str | None] = []
    for n, turn in enumerate(scenario.turns, 1):
        text = _turn_text(turn, settings)
        msg = _refusal(
            turn,
            is_last=n == last_idx,
            missing_tts=text is not None and not has_tts,
        )
        if msg:
            raise ValueError(f"turn {n}: {msg}")
        texts.append(text)
    return texts


async def _speak(n: int, text: str, tts: Tts) -> bytes:
    try:
        pcm = await tts(text)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(
            f"turn {n}: text-to-speech failed: {type(exc).__name__}"
        ) from None
    if not pcm or len(pcm) % 2:
        raise ValueError(f"turn {n}: text-to-speech returned bad audio")
    return pcm


async def _synthesize(texts: list[str | None], tts: Tts | None) -> dict[str, bytes]:
    spoken: dict[str, bytes] = {}
    if tts is None:
        return spoken
    for n, text in enumerate(texts, 1):
        if text is not None and text not in spoken:
            spoken[text] = await _speak(n, text, tts)
    return spoken


def _line_pcm(turn: ScenarioTurn, prep: _Prep) -> bytes | None:
    if (text := _turn_text(turn, prep.settings)) is not None:
        return prep.spoken[text]
    if turn.audio is not None:
        return _read_clip(prep.audio_root, turn.audio, prep.rate)
    return None


def _prepare_line(turn: ScenarioTurn, prev: _Line | None, prep: _Prep) -> _Line:
    start = _turn_start(turn, prep.settings)
    if turn.behaviour == "hang_up_mid_answer":
        return _Line([], 0, 0, start, hang_up=True)
    pcm = _line_pcm(turn, prep)
    if pcm is None:
        if prev is None:
            raise ValueError("repeat_previous has no previous line")
        return replace(prev, start=start)
    frames = split_frames(pcm)
    # Silero keeps RNN state across windows; use a fresh detector per clip.
    first, last = _speech_bounds(
        frames, load_vad(prep.rate), prep.settings.bot_speech_confidence
    )
    return _Line(frames, first, last, start)


def _prepare_sync(
    scenario: Scenario, prep: _Prep
) -> tuple[list[_Line], SileroVADAnalyzer, TurnModel | None]:
    lines: list[_Line] = []
    for n, turn in enumerate(scenario.turns, 1):
        try:
            lines.append(_prepare_line(turn, lines[-1] if lines else None, prep))
        except ValueError as exc:
            raise ValueError(f"turn {n}: {exc}") from exc
    turn_model = TurnModel(prep.rate) if prep.settings.use_turn_model else None
    return lines, load_vad(prep.rate), turn_model


@dataclass
class ScriptedCaller:
    """Plays pre-recorded clips and spoken text turns for a scripted scenario.

    Supports ``talk_over``, ``hang_up_mid_answer``, ``repeat_previous`` and
    ``hello_after_silence`` behaviours.
    """

    _lines: list[_Line]
    _rate: int
    _settings: CallerSettings
    _vad: SileroVADAnalyzer
    _turn_model: TurnModel | None

    @classmethod
    async def prepare(
        cls,
        scenario: Scenario,
        *,
        audio_root: Path,
        settings: CallerSettings,
        tts: Tts | None = None,
    ) -> Self:
        """Load VAD, synthesize text turns and read clips before the call starts.

        ``tts`` maps a turn's text to 16-bit mono PCM bytes at the WebSocket
        sample rate. Create one caller per call. Raises ``ValueError`` on a bad
        script, clip or TTS audio, and ``RuntimeError`` if ``tts`` fails.
        """
        rate = websocket_sample_rate()
        texts = _check_script(scenario, settings, has_tts=tts is not None)
        spoken = await _synthesize(texts, tts)
        prep = _Prep(audio_root, rate, settings, spoken)
        lines, vad, turn_model = await asyncio.to_thread(_prepare_sync, scenario, prep)
        return cls(lines, rate, settings, vad, turn_model)

    async def talk(self, connection: CallConnection, recorder: Recorder) -> str:
        """Play scenario turns over ``connection`` and record them on ``recorder``."""
        if recorder.rate != self._rate:
            raise ValueError(f"recorder rate {recorder.rate} != {self._rate}")
        bot = BotSpeech(recorder, self._settings, self._vad, self._turn_model)
        call = _Call(connection, recorder, bot)
        try:
            await call.run(
                self._lines, wait_for_last=self._settings.wait_for_last_answer
            )
        finally:
            await bot.close()
        return "scenario_end"
