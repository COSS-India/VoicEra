"""Through a real pipeline: what the STT heard during the greeting never reaches
the caller's turn.

Campaign 2 (9 Dec): 25 of 265 calls passed greeting-time text into the first
turn; 7 stuck open for ~2 minutes on a silent line. The Indic Nemotron server
kept re-sending the partial it built while the caller was muted. Here a fake
server does the same, and the pipeline is the one calls use: the STT inside our
ModelServiceSwitcher, then pipecat's user aggregator muted until the greeting
ends.
"""

from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock

import pytest
from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    Frame,
    InterimTranscriptionFrame,
    UserMuteStoppedFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMUserAggregator,
    LLMUserAggregatorParams,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.services.settings import STTSettings
from pipecat.tests.utils import SleepFrame, run_test
from pipecat.turns.user_mute import MuteUntilFirstBotCompleteUserMuteStrategy

from apps.providers.local.indic_nemotron.stt import IndicNemotronSTTService
from apps.runtime.services.language_switch.routes import LanguageRoute
from apps.runtime.services.language_switch.switcher import ModelServiceSwitcher

STALE = " ".join(["ನಮಸ್ಕಾರ"] * 31)


class RepeatingServer:
    """Re-sends its current partial every 20 ms, like the real server on a stuck line."""

    def __init__(self) -> None:
        self.queue: asyncio.Queue = asyncio.Queue()
        self.sent: list[dict] = []
        self.partial = STALE
        self._task = asyncio.create_task(self._repeat())

    async def _repeat(self) -> None:
        while True:
            if self.partial:
                await self.queue.put(json.dumps({"text": self.partial, "is_final": False}))
            await asyncio.sleep(0.02)

    def __aiter__(self):
        return self

    async def __anext__(self):
        return await self.queue.get()

    async def send(self, raw: str) -> None:
        msg = json.loads(raw)
        self.sent.append(msg)
        if msg.get("action") == "reset":
            self.partial = ""
            await self.queue.put(json.dumps({"status": "session_reset"}))
        elif msg.get("action") == "flush_eos":
            await self.queue.put(json.dumps({"text": self.partial, "is_final": True}))

    async def close(self) -> None:
        self._task.cancel()


class Recorder(FrameProcessor):
    def __init__(self) -> None:
        super().__init__()
        self.seen: list[tuple[FrameDirection, Frame]] = []

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        self.seen.append((direction, frame))
        await self.push_frame(frame, direction)


def _stt(server_holder: list) -> IndicNemotronSTTService:
    stt = IndicNemotronSTTService(ws_url="ws://test", language="kn")
    for name in ("start_processing_metrics", "stop_processing_metrics", "stop_ttfb_metrics", "start_ttfb_metrics"):
        setattr(stt, name, AsyncMock())

    async def connect() -> None:
        server = RepeatingServer()
        server_holder.append(server)
        stt._websocket = server
        stt._receiver_task = asyncio.create_task(stt._receive_handler())

    stt._connect = connect
    return stt


async def _call(stt: IndicNemotronSTTService) -> Recorder:
    switcher = ModelServiceSwitcher(
        kind="stt",
        services=[stt],
        routes={"kn": LanguageRoute(service=stt, settings_delta=STTSettings(language="kn"))},
        primary_language="kn",
    )
    recorder = Recorder()
    aggregator = LLMUserAggregator(
        LLMContext(),
        params=LLMUserAggregatorParams(user_mute_strategies=[MuteUntilFirstBotCompleteUserMuteStrategy()]),
    )
    await run_test(
        Pipeline([switcher, recorder, aggregator]),
        frames_to_send=[
            BotStartedSpeakingFrame(),      # the greeting plays; the server hears it
            SleepFrame(sleep=0.2),
            BotStoppedSpeakingFrame(),      # greeting done: caller unmuted
            SleepFrame(sleep=0.3),          # a silent line
        ],
    )
    return recorder


def _partials_after_unmute(recorder: Recorder) -> tuple[int, int]:
    unmute = next(
        i for i, (d, f) in enumerate(recorder.seen)
        if d == FrameDirection.UPSTREAM and isinstance(f, UserMuteStoppedFrame)
    )
    partials = [i for i, (_, f) in enumerate(recorder.seen) if isinstance(f, InterimTranscriptionFrame)]
    return sum(i < unmute for i in partials), sum(i > unmute for i in partials)


@pytest.mark.asyncio
async def test_greeting_partials_stop_at_unmute() -> None:
    servers: list = []
    recorder = await _call(_stt(servers))

    before, after = _partials_after_unmute(recorder)
    assert before > 0          # the server was hearing the greeting
    assert after == 0          # nothing of it reaches the caller's turn
    assert {"action": "reset"} in servers[0].sent


@pytest.mark.asyncio
async def test_without_the_reset_the_stale_partial_keeps_coming() -> None:
    """The failure this guards against: a stale partial every 20 ms after unmute."""
    servers: list = []
    stt = _stt(servers)
    stt._reset_session = AsyncMock()   # as before the fix
    recorder = await _call(stt)

    _, after = _partials_after_unmute(recorder)
    assert after > 5
