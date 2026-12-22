"""Indic Nemotron drops what it heard while the caller was muted (the greeting).

Campaign 2 (9 Dec): the server kept re-sending a partial built from audio heard
during the greeting, so a caller turn started on unmute and never ended on a
silent line. On unmute the adapter now asks the server to reset and drops
everything it sends until the reset is confirmed.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any
from unittest.mock import AsyncMock, patch

from pipecat.frames.frames import InterimTranscriptionFrame, TranscriptionFrame, UserMuteStoppedFrame
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

from apps.providers.local.indic_nemotron import stt as stt_module
from apps.providers.local.indic_nemotron.stt import IndicNemotronSTTService

STALE = " ".join(["ನಮಸ್ಕಾರ"] * 31)


class FakeServer:
    """Websocket stand-in: records what the adapter sends, replays what we queue."""

    def __init__(self, on_reset=None) -> None:
        self.queue: asyncio.Queue = asyncio.Queue()
        self.sent: list[dict] = []
        self._on_reset = on_reset or []

    def __aiter__(self):
        return self

    async def __anext__(self):
        return await self.queue.get()

    async def send(self, raw: str) -> None:
        msg = json.loads(raw)
        self.sent.append(msg)
        if msg.get("action") == "reset":
            for reply in self._on_reset:
                await self.queue.put(json.dumps(reply))

    async def say(self, text: str, final: bool = False) -> None:
        await self.queue.put(json.dumps({"text": text, "is_final": final}))


def _service() -> IndicNemotronSTTService:
    stt = IndicNemotronSTTService(ws_url="ws://test")
    for name in ("start_processing_metrics", "stop_processing_metrics", "stop_ttfb_metrics", "start_ttfb_metrics"):
        setattr(stt, name, AsyncMock())
    return stt


async def _run(stt: IndicNemotronSTTService, steps) -> list[tuple[str, str]]:
    """Run the receiver while ``steps()`` drives it; return (kind, text) of pushed transcripts."""
    pushed: list[Any] = []

    async def record(_self, frame, direction=None) -> None:
        pushed.append(frame)

    with patch.object(FrameProcessor, "push_frame", record):
        task = asyncio.create_task(stt._receive_handler())
        try:
            await steps()
            await asyncio.sleep(0.01)
        finally:
            task.cancel()
    return [
        ("final" if isinstance(f, TranscriptionFrame) else "partial", f.text)
        for f in pushed
        if isinstance(f, (TranscriptionFrame, InterimTranscriptionFrame))
    ]


def test_unmute_sends_reset_and_drops_partials_until_confirmed() -> None:
    async def scenario():
        stt = _service()
        # The server answers the reset with one stale partial still in flight, then confirms.
        server = stt._websocket = FakeServer(on_reset=[{"text": STALE, "is_final": False}, {"status": "session_reset"}])

        async def steps():
            await server.say(STALE)                      # heard during the greeting
            await asyncio.sleep(0.01)
            await stt.process_frame(UserMuteStoppedFrame(), FrameDirection.UPSTREAM)
            await asyncio.sleep(0.01)
            await server.say("ಹೌದು")                      # the caller's real answer
            await server.say("ಹೌದು", final=True)

        return server.sent, await _run(stt, steps)

    sent, transcripts = asyncio.run(scenario())
    assert sent == [{"action": "reset"}]
    # The greeting-time partial got through before unmute (the aggregator mutes it);
    # after unmute, only what the caller said after the reset.
    assert transcripts == [("partial", STALE), ("partial", "ಹೌದು"), ("final", "ಹೌದು")]


def test_drop_ends_if_the_reset_is_never_confirmed() -> None:
    async def scenario():
        stt = _service()
        server = stt._websocket = FakeServer()          # an older server: no session_reset

        async def steps():
            with patch.object(stt_module, "RESET_ACK_TIMEOUT_SECONDS", 0.05):
                await stt.process_frame(UserMuteStoppedFrame(), FrameDirection.UPSTREAM)
            await server.say(STALE)                      # within the window: dropped
            await asyncio.sleep(0.1)
            await server.say("ಹೌದು")                      # after it: kept

        return await _run(stt, steps)

    assert asyncio.run(scenario()) == [("partial", "ಹೌದು")]


def test_no_reset_without_a_connection() -> None:
    async def scenario():
        stt = _service()
        await stt.process_frame(UserMuteStoppedFrame(), FrameDirection.UPSTREAM)
        return stt._discard_until

    with patch.object(FrameProcessor, "push_frame", AsyncMock()):
        assert asyncio.run(scenario()) == 0.0


def test_a_failed_reset_does_not_break_the_call() -> None:
    async def scenario():
        stt = _service()

        class Broken:
            async def send(self, raw):
                raise ConnectionError("gone")

        stt._websocket = Broken()
        await stt.process_frame(UserMuteStoppedFrame(), FrameDirection.UPSTREAM)
        return stt._discard_until

    with patch.object(FrameProcessor, "push_frame", AsyncMock()):
        assert asyncio.run(scenario()) == 0.0  # no exception, and nothing is dropped


def test_unmute_also_drops_greeting_audio_not_sent_yet() -> None:
    async def scenario():
        stt = _service()
        server = stt._websocket = FakeServer()
        stt._tx_buf.extend(b"\x01\x02" * 100)            # heard in the greeting, still buffered
        waiting = asyncio.Event()
        stt._flush_waits.append((waiting, 0.0))
        await stt.process_frame(UserMuteStoppedFrame(), FrameDirection.UPSTREAM)
        return server.sent, bytes(stt._tx_buf), waiting.is_set(), len(stt._flush_waits)

    with patch.object(FrameProcessor, "push_frame", AsyncMock()):
        assert asyncio.run(scenario()) == ([{"action": "reset"}], b"", True, 0)


def test_each_final_answering_a_flush_is_marked_finalized() -> None:
    """Also when the second flush is sent before the first final arrives."""

    async def scenario():
        stt = _service()
        server = stt._websocket = FakeServer()
        pushed: list[Any] = []

        async def record(_self, frame, direction=None) -> None:
            pushed.append(frame)

        with patch.object(FrameProcessor, "push_frame", record):
            task = asyncio.create_task(stt._receive_handler())
            await stt._flush_utterance()
            await stt._flush_utterance()
            await server.say("ಒಂದು", final=True)
            await server.say("ಎರಡು", final=True)
            await asyncio.sleep(0.01)
            task.cancel()
        return [(f.text, f.finalized) for f in pushed if isinstance(f, TranscriptionFrame)]

    assert asyncio.run(scenario()) == [("ಒಂದು", True), ("ಎರಡು", True)]
