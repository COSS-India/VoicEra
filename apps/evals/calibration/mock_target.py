"""Mock VoicEra WebSocket target speaking Pipecat protobuf frames."""

from __future__ import annotations

import asyncio
import contextlib
import math
import sys
import time
from array import array
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Literal, Self

from google.protobuf.message import DecodeError
from pipecat.frames.frames import (
    Frame,
    InputAudioRawFrame,
    InterruptionFrame,
    OutputAudioRawFrame,
    OutputTransportMessageFrame,
)
from pipecat.serializers.protobuf import ProtobufFrameSerializer
from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.exceptions import ConnectionClosed

_LOUD_THRESHOLD = 327
_PIECE_S = 0.04


def tone(seconds: float, rate: int = 16000) -> bytes:
    """440 Hz PCM16 mono sine at half full scale, loud from the first few samples."""
    n = round(seconds * rate)
    samples = array(
        "h", (round(16384 * math.sin(2 * math.pi * 440 * i / rate)) for i in range(n))
    )
    if sys.byteorder == "big":
        samples.byteswap()
    return samples.tobytes()


def _is_loud(pcm: bytes) -> bool:
    samples = array("h")
    samples.frombytes(pcm[: len(pcm) & ~1])
    if sys.byteorder == "big":
        samples.byteswap()
    return bool(samples) and (
        max(samples) > _LOUD_THRESHOLD or min(samples) < -_LOUD_THRESHOLD
    )


def _piece_bytes(rate: int) -> int:
    return max(2, round(rate * _PIECE_S) * 2)


async def _sleep_until(deadline: float) -> None:
    remaining = deadline - time.monotonic()
    if remaining > 0:
        await asyncio.sleep(remaining)


async def _wait_until(event: asyncio.Event, deadline: float) -> bool:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return False
    try:
        await asyncio.wait_for(event.wait(), timeout=remaining)
    except TimeoutError:
        return False
    return True


async def _cancel_task(task: asyncio.Task[None]) -> None:
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


async def _send_item(
    ws: ServerConnection, serializer: ProtobufFrameSerializer, item: Frame | bytes
) -> None:
    payload = item if isinstance(item, bytes) else await serializer.serialize(item)
    if payload is not None:
        await ws.send(payload)


@dataclass(frozen=True)
class MockBehaviour:
    """Configurable timing and audio behaviour for MockTarget.

    A frame is loud if any sample is above -40 dBFS (abs > 327).
    Caller speech ends at arrival time + length of its last loud frame.
    "Nobody has spoken" counts from the end of the last caller speech or
    bot speech other than the prompt (or from connecting).
    Bot audio goes out in 40 ms pieces, sent ``pace`` times as fast as it
    plays (a Pipecat agent uses about 2).
    Reply delays should be at least 0.1 s; a shorter one can fire between
    two frames of the caller's speech.
    ``messages`` lists RTVI message types the bot sends around each clip,
    from "bot-started-speaking" (before it) and "bot-stopped-speaking"
    (once it has played, or after an interruption).
    """

    greeting: bytes = b""
    greeting_delay_s: float = 0.0
    reply: bytes = b""
    reply_delays_s: Sequence[float] = (1.0,)
    stop_delay_s: float | None = None
    prompt: bytes = b""
    prompt_after_s: float | None = None
    hang_up_after_s: float | None = None
    rate: int = 16000
    pace: float = 1.0
    messages: Sequence[str] = ()

    def __post_init__(self) -> None:
        if self.pace <= 0:
            raise ValueError(f"pace must be positive, got {self.pace}")


_DEFAULT_BEHAVIOUR = MockBehaviour()


@dataclass(frozen=True)
class Spoken:
    """Ground truth of one clip spoken by the bot."""

    kind: Literal["greeting", "reply", "prompt"]
    start: float  # time.monotonic() of the first piece
    end: float  # when the agent stops being heard
    caller_end: float | None = None  # for a reply: when the caller's speech ended


@dataclass(frozen=True)
class ReceivedAudio:
    """One audio frame received from a caller."""

    t: float  # time.monotonic() when it arrived
    pcm: bytes
    rate: int


@dataclass
class MockCall:
    """One WebSocket connection handled by MockTarget."""

    path: str  # request path with the query string
    audio: list[ReceivedAudio] = field(default_factory=list)
    spoken: list[Spoken] = field(default_factory=list)
    hung_up_at: float | None = None


async def _read_audio(
    serializer: ProtobufFrameSerializer, raw: bytes | str
) -> InputAudioRawFrame | None:
    if not isinstance(raw, bytes):
        return None
    try:
        frame = await serializer.deserialize(raw)
    except (DecodeError, TypeError, ValueError):
        return None
    return frame if isinstance(frame, InputAudioRawFrame) else None


class _Bot:
    """Per-call state machine driving timed greeting, replies, prompts, and hang-up."""

    def __init__(
        self, ws: ServerConnection, call: MockCall, behaviour: MockBehaviour
    ) -> None:
        self._ws = ws
        self._call = call
        self._b = behaviour
        self.serializer = ProtobufFrameSerializer()
        self._connected_at = time.monotonic()
        self._last_speech = self._connected_at
        self._caller_end = self._connected_at
        self._reply_pending = False
        self._reply_idx = 0
        self._prompt_used = False
        self._speaking = False
        self._stop_at: float | None = None
        self._wake = asyncio.Event()

    async def close(self) -> None:
        await self._ws.close(1000)

    def heard(self, t: float, frame: InputAudioRawFrame) -> None:
        if not _is_loud(frame.audio):
            return
        self._caller_end = t + len(frame.audio) / (2 * frame.sample_rate)
        self._last_speech = max(self._last_speech, self._caller_end)
        self._reply_pending = bool(self._b.reply)
        self._prompt_used = False
        self._arm_stop(t)
        self._wake.set()

    def _arm_stop(self, t: float) -> None:
        if not self._speaking or self._stop_at is not None:
            return
        if self._b.stop_delay_s is not None:
            self._stop_at = t + self._b.stop_delay_s

    def _stopped(self, due: float) -> bool:
        return self._stop_at is not None and due >= self._stop_at

    def _reply_delay(self) -> float:
        delays = self._b.reply_delays_s
        return delays[self._reply_idx % len(delays)] if delays else 0.0

    def _prompt_due(self) -> float | None:
        if not self._b.prompt or self._prompt_used:
            return None
        if self._b.prompt_after_s is None:
            return None
        return self._last_speech + self._b.prompt_after_s

    def _next_action(self) -> tuple[str, float] | None:
        if self._reply_pending:
            return ("reply", self._caller_end + self._reply_delay())
        candidates: list[tuple[float, str]] = []
        prompt_due = self._prompt_due()
        if prompt_due is not None:
            candidates.append((prompt_due, "prompt"))
        if self._b.hang_up_after_s is not None:
            candidates.append((self._last_speech + self._b.hang_up_after_s, "hang_up"))
        if not candidates:
            return None
        due, kind = min(candidates, key=lambda item: item[0])
        return (kind, due)

    async def run(self) -> None:
        try:
            await self._run_loop()
        except ConnectionClosed:
            return

    async def _run_loop(self) -> None:
        await self._play_greeting()
        while await self._step():
            pass

    async def _play_greeting(self) -> None:
        if not self._b.greeting:
            return
        await _sleep_until(self._connected_at + self._b.greeting_delay_s)
        await self._say("greeting", self._b.greeting)

    async def _step(self) -> bool:
        self._wake.clear()
        action = self._next_action()
        if action is None:
            await self._wake.wait()
            return True
        kind, due = action
        if await _wait_until(self._wake, due):
            return True
        return await self._perform(kind)

    async def _perform(self, kind: str) -> bool:
        if kind == "reply":
            caller_end = self._caller_end
            # Clear before awaiting so caller speech during playback arms the next reply.
            self._reply_pending = False
            self._reply_idx += 1
            await self._say("reply", self._b.reply, caller_end)
            return True
        if kind == "prompt":
            self._prompt_used = True
            await self._say("prompt", self._b.prompt)
            return True
        self._call.hung_up_at = time.monotonic()
        await self._ws.close(1000)
        return False

    async def _tell(self, kind: str) -> None:
        if kind in self._b.messages:
            await _send_item(
                self._ws,
                self.serializer,
                OutputTransportMessageFrame(message={"label": "rtvi-ai", "type": kind}),
            )

    async def _say(
        self,
        kind: Literal["greeting", "reply", "prompt"],
        clip: bytes,
        caller_end: float | None = None,
    ) -> None:
        start = time.monotonic()
        self._speaking = True
        try:
            await self._tell("bot-started-speaking")
            draft = Spoken(kind, start, start, caller_end)
            spoken, interrupted = await self._send_clip(clip, draft)
            natural_end = spoken.end if spoken is not None else start
            if await self._wait_playout(natural_end) or interrupted:
                spoken = await self._interrupt(spoken)
            await self._tell("bot-stopped-speaking")
            if spoken is not None and kind != "prompt":
                self._last_speech = max(self._last_speech, spoken.end)
        finally:
            self._speaking = False
            self._stop_at = None

    async def _send_clip(
        self, clip: bytes, draft: Spoken
    ) -> tuple[Spoken | None, bool]:
        sent = [0]
        try:
            interrupted = await self._stream(clip, draft.start, sent)
        finally:
            spoken = self._record_sent(draft, sent[0])
        return (spoken, interrupted)

    async def _stream(self, clip: bytes, start: float, sent: list[int]) -> bool:
        step = _piece_bytes(self._b.rate)
        for idx, offset in enumerate(range(0, len(clip), step)):
            piece = clip[offset : offset + step]
            due = start + idx * _PIECE_S / self._b.pace
            if not await self._send_one(piece, due):
                return True
            sent[0] += len(piece)
        return False

    def _record_sent(self, draft: Spoken, sent: int) -> Spoken | None:
        if not sent:
            return None
        spoken = replace(draft, end=draft.start + sent / (2 * self._b.rate))
        self._call.spoken.append(spoken)
        return spoken

    async def _wait_playout(self, natural_end: float) -> bool:
        while True:
            self._wake.clear()
            stop_at = self._stop_at
            deadline = min(natural_end, stop_at) if stop_at is not None else natural_end
            if not await _wait_until(self._wake, deadline):
                return stop_at is not None and stop_at <= natural_end

    async def _interrupt(self, spoken: Spoken | None) -> Spoken | None:
        if spoken is not None:
            now = time.monotonic()
            spoken = replace(spoken, end=min(spoken.end, now))
            self._call.spoken[-1] = spoken
        await _send_item(self._ws, self.serializer, InterruptionFrame())
        return spoken

    async def _send_one(self, piece: bytes, due: float) -> bool:
        if self._stopped(due):
            return False
        await _sleep_until(due)
        if self._stopped(due):
            return False
        payload = await self.serializer.serialize(
            OutputAudioRawFrame(piece, self._b.rate, 1)
        )
        if payload is not None:
            await self._ws.send(payload)
        return True


class MockTarget:
    """Async context manager; listens on 127.0.0.1 on a free port.

    on_connect: sent in order as soon as a call connects; a Frame is serialized,
        bytes go out unchanged.
    hang_up_after: close with code 1000 after that many audio frames.
    """

    def __init__(
        self,
        *,
        on_connect: Sequence[Frame | bytes] = (),
        hang_up_after: int | None = None,
        behaviour: MockBehaviour = _DEFAULT_BEHAVIOUR,
    ) -> None:
        self._on_connect = tuple(on_connect)
        self._hang_up_after = hang_up_after
        self._behaviour = behaviour
        self.calls: list[MockCall] = []
        self._server: Server | None = None
        self._port: int | None = None

    def url(self, path: str = "/agent/org/agent?call_id=c1") -> str:
        """WebSocket URL for this target at ``path``."""
        if self._port is None:
            raise RuntimeError("MockTarget is not running")
        return f"ws://127.0.0.1:{self._port}{path}"

    async def _greet(
        self, ws: ServerConnection, serializer: ProtobufFrameSerializer
    ) -> None:
        for item in self._on_connect:
            await _send_item(ws, serializer, item)

    async def _receive_all(
        self, ws: ServerConnection, call: MockCall, bot: _Bot
    ) -> None:
        async for raw in ws:
            if await self._receive_one(call, bot, raw):
                return

    async def _receive_one(self, call: MockCall, bot: _Bot, raw: bytes | str) -> bool:
        t = time.monotonic()
        frame = await _read_audio(bot.serializer, raw)
        if frame is None:
            return False
        call.audio.append(ReceivedAudio(t=t, pcm=frame.audio, rate=frame.sample_rate))
        bot.heard(t, frame)
        if self._hang_up_after is not None and len(call.audio) >= self._hang_up_after:
            await bot.close()
            return True
        return False

    async def _handle(self, ws: ServerConnection) -> None:
        path = ws.request.path if ws.request is not None else ""
        call = MockCall(path=path)
        self.calls.append(call)
        bot = _Bot(ws, call, self._behaviour)
        await self._greet(ws, bot.serializer)
        task = asyncio.create_task(bot.run())
        try:
            await self._receive_all(ws, call, bot)
        finally:
            await _cancel_task(task)

    async def __aenter__(self) -> Self:
        # Unbounded queue so burst sends cannot block reading the caller's close frame.
        self._server = await serve(self._handle, "127.0.0.1", 0, max_queue=None)
        self._port = self._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *exc: object) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
            self._port = None
