"""Simulated caller: transcribes agent speech, decides replies, speaks via TTS."""

from __future__ import annotations

import asyncio
import contextlib
import itertools
from dataclasses import dataclass
from typing import Any, Self

from pipecat.audio.vad.silero import SileroVADAnalyzer

from apps.evals.caller.bot_speech import BotSpeech, load_vad
from apps.evals.caller.caller_llm import Decide, Reply, Said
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


def _load_models(
    rate: int, use_turn_model: bool
) -> tuple[SileroVADAnalyzer, SileroVADAnalyzer, TurnModel | None]:
    # Preload a second detector for _build_line; loading per line takes ~21 ms under the GIL.
    return load_vad(rate), load_vad(rate), TurnModel(rate) if use_turn_model else None


def _utterance_mark(bot: BotSpeech) -> tuple[int, float]:
    return (len(bot.utterances), bot.utterances[-1].end if bot.utterances else 0.0)


def _new_agent_audio(
    recorder: Recorder, bot: BotSpeech, heard_to: float
) -> tuple[bytes | None, float]:
    # Pure silence sent to STT comes back as an invented word, so send only detected speech.
    new = [u for u in bot.utterances if u.end > heard_to]
    if not new:
        return None, heard_to
    start_s = max(heard_to, new[0].start - _SPEECH_MARGIN_S)
    end_s = new[-1].end + _SPEECH_MARGIN_S
    start_byte = round(start_s * recorder.rate) * 2
    end_byte = round(end_s * recorder.rate) * 2
    return recorder.bot_audio(start_byte)[: end_byte - start_byte], new[-1].end


def _build_line(pcm: bytes, vad: SileroVADAnalyzer, confidence: float) -> _Line:
    if not pcm or len(pcm) % 2:
        raise ValueError("text-to-speech returned bad audio")
    frames = split_frames(pcm)
    # Reuse the detector loaded in prepare (per-line load takes ~21 ms under the GIL);
    # reset RNN states before each clip so prior audio does not bleed across lines.
    vad._model.reset_states()
    first, last = _speech_bounds(frames, vad, confidence)
    return _Line(frames, first, last, "after_bot_stops")


def _end_reason(goal_met: bool) -> str:
    return "scenario_end" if goal_met else "farmer_gave_up"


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
        vad, line_vad, turn_model = await asyncio.to_thread(
            _load_models, rate, thresholds.caller.use_turn_model
        )
        return cls(rate, thresholds, services, vad, line_vad, turn_model)

    async def _prepare_turn(
        self, audio: bytes | None, said: list[Said], *, final: bool
    ) -> _TurnResult:
        text = await self._services.hear(audio) if audio is not None else None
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
        while True:
            await _wait_for_agent(call, no_answer_s)
            audio, next_heard_to = _new_agent_audio(call.recorder, call.bot, heard_to)
            mark = _utterance_mark(call.bot)
            task = asyncio.create_task(self._prepare_turn(audio, said, final=final))
            result = await _wait_for_turn(call, task, mark)
            if result is not None:
                return result, next_heard_to

    async def _converse(self, call: _Call) -> str:
        said: list[Said] = []
        heard_to = 0.0
        max_turns = self._thresholds.calls.farmer_max_turns
        for turn in itertools.count():
            (agent_text, reply, line), heard_to = await self._next_turn(
                call, said, heard_to, final=turn == max_turns
            )
            said.append(Said("agent", agent_text))
            if line is None:
                return _end_reason(reply.goal_met)
            said.append(Said("caller", reply.say))
            await call.play(line)
            if reply.end:
                return _end_reason(reply.goal_met)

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
