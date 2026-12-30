"""Simulated caller: transcribes agent speech, decides replies, speaks via TTS."""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
from dataclasses import dataclass, field
from typing import Any, Self

from pipecat.audio.vad.silero import SileroVADAnalyzer

from apps.evals.caller.bot_speech import BotSpeech, load_vad
from apps.evals.caller.caller_llm import Decide, Reply, Said, load_prompt
from apps.evals.caller.client import CallConnection, split_frames
from apps.evals.caller.recorder import Recorder
from apps.evals.caller.scripted import _SILENCE, Tts, _Call, _Line, _speech_bounds
from apps.evals.caller.stt import Stt
from apps.evals.caller.turn_model import TurnModel
from apps.evals.common.config import Thresholds
from apps.evals.contracts import Scenario
from apps.runtime.constants import websocket_sample_rate

_SPEECH_MARGIN_S = 0.3
_TurnResult = tuple[str | None, Reply, _Line | None]


@dataclass(frozen=True)
class _Heard:
    audio: bytes | None
    start_s: float | None
    end_s: float | None
    heard_to: float


def _load_models(
    rate: int, use_turn_model: bool
) -> tuple[SileroVADAnalyzer, SileroVADAnalyzer, TurnModel | None]:
    # Preload a second detector for _build_line; loading per line takes ~21 ms under the GIL.
    return load_vad(rate), load_vad(rate), TurnModel(rate) if use_turn_model else None


def _utterance_mark(bot: BotSpeech) -> tuple[int, float]:
    return (len(bot.utterances), bot.utterances[-1].end if bot.utterances else 0.0)


def _new_agent_audio(
    recorder: Recorder, bot: BotSpeech, heard_to: float
) -> _Heard:
    # Pure silence sent to STT comes back as an invented word, so send only detected speech.
    new = [u for u in bot.utterances if u.end > heard_to]
    if not new:
        return _Heard(None, None, None, heard_to)
    start_s = max(heard_to, new[0].start - _SPEECH_MARGIN_S)
    end_s = new[-1].end + _SPEECH_MARGIN_S
    start_byte = round(start_s * recorder.rate) * 2
    end_byte = round(end_s * recorder.rate) * 2
    return _Heard(
        recorder.bot_audio(start_byte)[: end_byte - start_byte],
        new[0].start,
        new[-1].end,
        new[-1].end,
    )


def _build_line(pcm: bytes, vad: SileroVADAnalyzer, confidence: float) -> _Line:
    if not pcm or len(pcm) % 2:
        raise ValueError("text-to-speech returned bad audio")
    frames = split_frames(pcm)
    # Reuse the detector loaded in prepare (per-line load takes ~21 ms under the GIL);
    # reset RNN states before each clip so prior audio does not bleed across lines.
    vad._model.reset_states()
    first, last = _speech_bounds(frames, vad, confidence)
    return _Line(frames, first, last, "after_bot_stops")


async def _cancel_task(task: asyncio.Task[Any]) -> None:
    if not task.done():
        task.cancel()
    with contextlib.suppress(Exception):
        try:
            await task
        except asyncio.CancelledError:
            if not task.cancelled():
                raise


async def _wait_for_agent(call: _Call, no_answer_s: float) -> None:
    while not (
        call._due("after_bot_stops")
        or call.bot.quiet_for(call.now, since=call.asked_to) >= no_answer_s
    ):
        await call.send(_SILENCE, speech=False)


async def _wait_for_turn(
    call: _Call, task: asyncio.Task[_TurnResult], mark: tuple[int, float]
) -> _TurnResult | None:
    try:
        while not task.done():
            await call.send(_SILENCE, speech=False)
            if _utterance_mark(call.bot) != mark:
                await _cancel_task(task)
                return None
        return await task
    except BaseException:
        await _cancel_task(task)
        raise


@dataclass(frozen=True)
class CallerServices:
    """How the caller hears, decides and speaks."""

    hear: Stt
    decide: Decide
    speak: Tts


@dataclass
class SimulatedCaller:
    """One simulated caller per call."""

    _rate: int
    _thresholds: Thresholds
    _services: CallerServices
    _vad: SileroVADAnalyzer
    _line_vad: SileroVADAnalyzer
    _turn_model: TurnModel | None
    _prompt_version: str
    _lines: list[dict[str, Any]] = field(default_factory=list)
    _goal_met: bool | None = None

    @classmethod
    async def prepare(
        cls,
        scenario: Scenario,
        *,
        thresholds: Thresholds,
        services: CallerServices,
    ) -> Self:
        """Prepare a simulated caller for ``scenario`` before the call starts."""
        if scenario.brief is None:
            raise ValueError("simulated caller requires a scenario brief")
        rate = websocket_sample_rate()
        prompt_version = load_prompt().version
        vad, line_vad, turn_model = await asyncio.to_thread(
            _load_models, rate, thresholds.caller.use_turn_model
        )
        return cls(
            rate, thresholds, services, vad, line_vad, turn_model, prompt_version
        )

    def _note_agent(self, slot: int, text: str | None, heard: _Heard) -> None:
        entry: dict[str, Any] = {
            "who": "agent",
            "text": text,
            "start_s": heard.start_s,
            "end_s": heard.end_s,
        }
        if slot < len(self._lines):
            self._lines[slot] = entry
        else:
            self._lines.append(entry)

    async def _play_caller(self, call: _Call, text: str, line: _Line) -> None:
        entry: dict[str, Any] = {
            "who": "caller",
            "text": text,
            "start_s": call.now,
            "end_s": None,
        }
        self._lines.append(entry)
        await call.play(line)
        entry["start_s"] = call.asked_from
        entry["end_s"] = call.asked_to

    async def _prepare_turn(
        self,
        heard: _Heard,
        slot: int,
        said: list[Said],
        *,
        final: bool,
    ) -> _TurnResult:
        text = (
            await self._services.hear(heard.audio)
            if heard.audio is not None
            else None
        )
        self._note_agent(slot, text, heard)
        reply = await self._services.decide([*said, Said("agent", text)])
        if final:
            return text, reply, None
        pcm = await self._services.speak(reply.say)
        line = await asyncio.to_thread(
            _build_line,
            pcm,
            self._line_vad,
            self._thresholds.caller.bot_speech_confidence,
        )
        return text, reply, line

    async def _next_turn(
        self, call: _Call, said: list[Said], heard_to: float, *, final: bool
    ) -> tuple[_TurnResult, float]:
        no_answer_s = self._thresholds.simulated_caller.no_answer_s
        slot = len(self._lines)
        while True:
            await _wait_for_agent(call, no_answer_s)
            heard = _new_agent_audio(call.recorder, call.bot, heard_to)
            mark = _utterance_mark(call.bot)
            task = asyncio.create_task(
                self._prepare_turn(heard, slot, said, final=final)
            )
            result = await _wait_for_turn(call, task, mark)
            if result is not None:
                return result, heard.heard_to

    async def _converse(self, call: _Call) -> str:
        said: list[Said] = []
        heard_to = 0.0
        max_turns = self._thresholds.calls.simulated_max_turns
        for turn in itertools.count():
            (agent_text, reply, line), heard_to = await self._next_turn(
                call, said, heard_to, final=turn == max_turns
            )
            said.append(Said("agent", agent_text))
            if line is None or reply.end:
                self._goal_met = reply.goal_met
            if line is None:
                return "max_turns"
            said.append(Said("caller", reply.say))
            await self._play_caller(call, reply.say, line)
            if reply.end:
                return "caller_ended"

    async def talk(self, connection: CallConnection, recorder: Recorder) -> str:
        """Converse over ``connection`` and record audio on ``recorder``."""
        if recorder.rate != self._rate:
            raise ValueError(f"recorder rate {recorder.rate} != {self._rate}")
        bot = BotSpeech(recorder, self._thresholds.caller, self._vad, self._turn_model)
        call = _Call(connection, recorder, bot)
        try:
            return await self._converse(call)
        finally:
            await bot.close()

    @property
    def about(self) -> dict[str, Any]:
        """LLM provider, model, prompt version, temperature and ``goal_met``
        (the caller's own opinion, not a pass; None when the call broke before
        the caller decided to end)."""
        sim = self._thresholds.simulated_caller
        return {
            "provider": sim.llm_provider,
            "model": sim.llm_model,
            "prompt_version": self._prompt_version,
            "temperature": sim.llm_temperature,
            "goal_met": self._goal_met,
        }

    def texts(self) -> bytes:
        """Both sides' text so far, one JSON line per turn."""
        if not self._lines:
            return b""
        return (
            "\n".join(json.dumps(line, ensure_ascii=False) for line in self._lines)
            + "\n"
        ).encode("utf-8")
