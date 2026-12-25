"""Abuse and edge-case tests for the WebSocket caller client."""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from contextlib import asynccontextmanager
from typing import Any

import pytest
from pipecat.frames.frames import Frame, InputAudioRawFrame, OutputAudioRawFrame
from pipecat.serializers.protobuf import ProtobufFrameSerializer
from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed

from apps.evals.calibration.mock_target import MockTarget
from apps.evals.caller.client import (
    FRAME_SAMPLES,
    CallClosed,
    CallConnection,
    ConnectFailed,
)

TIMEOUT = 1.0
RATE = 16000
FRAME_BYTES = FRAME_SAMPLES * 2
FRAME_INTERVAL = FRAME_SAMPLES / RATE
SILENT_FRAME = b"\x00" * FRAME_BYTES


def _noop(frame: Frame, t: float) -> None:
    pass


async def _serialize_audio(
    pcm: bytes = SILENT_FRAME,
    *,
    serializer: ProtobufFrameSerializer | None = None,
) -> bytes:
    ser = serializer or ProtobufFrameSerializer()
    payload = await ser.serialize(OutputAudioRawFrame(pcm, RATE, 1))
    assert isinstance(payload, bytes)
    return payload


async def _send_n(conn: CallConnection, count: int) -> list[float]:
    return [await conn.send_frame(SILENT_FRAME) for _ in range(count)]


async def _wait_until(predicate: Callable[[], bool], timeout: float = TIMEOUT) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(0.01)
    return predicate()


def _assert_pace(times: list[float], count: int) -> None:
    assert times[-1] - times[0] == pytest.approx((count - 1) * FRAME_INTERVAL, rel=0.05)


async def _send_paced(
    ws: ServerConnection,
    payloads: Iterable[bytes],
    interval: float = 0.04,
) -> None:
    start = time.monotonic()
    with contextlib.suppress(ConnectionClosed):
        for i, payload in enumerate(payloads):
            await asyncio.sleep(max(0.0, start + i * interval - time.monotonic()))
            await ws.send(payload)


@asynccontextmanager
async def raw_server(
    handler: Callable[[ServerConnection], Awaitable[None]],
    **serve_options: Any,
) -> AsyncIterator[str]:
    conns: set[ServerConnection] = set()
    tasks: set[asyncio.Task[None]] = set()

    async def wrapped(ws: ServerConnection) -> None:
        conns.add(ws)
        task = asyncio.current_task()
        if task is not None:
            tasks.add(task)
        try:
            await handler(ws)
        finally:
            conns.discard(ws)
            if task is not None:
                tasks.discard(task)

    server = await serve(wrapped, "127.0.0.1", 0, **serve_options)
    port = server.sockets[0].getsockname()[1]
    try:
        yield f"ws://127.0.0.1:{port}/agent"
    finally:
        for ws in list(conns | server.connections):
            if ws.transport is not None:
                ws.transport.abort()
        for task in list(tasks):
            task.cancel()
        server.close()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(server.wait_closed(), timeout=TIMEOUT)


@pytest.mark.asyncio
async def test_leaving_while_the_bot_floods_us_is_quick() -> None:
    payload = await _serialize_audio()

    async def handler(ws: ServerConnection) -> None:
        with contextlib.suppress(ConnectionClosed):
            while True:
                await ws.send(payload)

    async with raw_server(handler) as url:
        async with CallConnection(url, rate=RATE, on_frame=_noop):
            await asyncio.sleep(0.2)
            leaving = time.monotonic()
        elapsed = time.monotonic() - leaving
    assert elapsed < 1.0


@pytest.mark.asyncio
async def test_leaving_a_frozen_agent_is_bounded() -> None:
    async def handler(ws: ServerConnection) -> None:
        assert ws.transport is not None
        ws.transport.pause_reading()
        await asyncio.sleep(25.0)

    async with raw_server(handler) as url:
        async with CallConnection(url, rate=RATE, on_frame=_noop) as conn:
            await conn.send_frame(SILENT_FRAME)
            leaving = time.monotonic()
        elapsed = time.monotonic() - leaving
    assert elapsed < 3.0
    assert conn.closed.is_set()
    assert conn.close_code is None


@pytest.mark.asyncio
async def test_dropped_connection_is_seen() -> None:
    async def handler(ws: ServerConnection) -> None:
        await asyncio.sleep(0.2)
        assert ws.transport is not None
        ws.transport.abort()

    async with (
        raw_server(handler) as url,
        CallConnection(url, rate=RATE, on_frame=_noop) as conn,
    ):
        with pytest.raises(CallClosed):
            await _send_n(conn, 100)
        await asyncio.wait_for(conn.closed.wait(), timeout=TIMEOUT)
        assert conn.close_code == 1006


@pytest.mark.asyncio
async def test_agent_rejects_the_call_after_connecting() -> None:
    async def handler(ws: ServerConnection) -> None:
        await ws.close(1008, "policy")

    async with (
        raw_server(handler) as url,
        CallConnection(url, rate=RATE, on_frame=_noop) as conn,
    ):
        await asyncio.wait_for(conn.closed.wait(), timeout=TIMEOUT)
        assert conn.closed.is_set()
        assert conn.close_code == 1008


@pytest.mark.asyncio
async def test_http_rejection_raises_connect_failed() -> None:
    async def handler(ws: ServerConnection) -> None:
        pass

    async with raw_server(
        handler,
        process_request=lambda conn, _req: conn.respond(403, "forbidden"),
    ) as url:
        with pytest.raises(ConnectFailed) as exc_info:
            async with CallConnection(url, rate=RATE, on_frame=_noop):
                pass
    assert exc_info.value.__cause__ is not None


@pytest.mark.asyncio
async def test_junk_messages_do_not_end_the_call() -> None:
    pcm = b"\xaa\xbb\xcc\xdd"
    payload = await _serialize_audio(pcm)
    received: list[Frame] = []
    got_one = asyncio.Event()

    def on_frame(frame: Frame, _t: float) -> None:
        received.append(frame)
        got_one.set()

    async def handler(ws: ServerConnection) -> None:
        await ws.send("not protobuf")
        await ws.send(b"")
        await ws.send(b"\xff\xff")
        await ws.send(payload)
        with contextlib.suppress(TimeoutError, ConnectionClosed):
            await asyncio.wait_for(ws.wait_closed(), timeout=5.0)

    async with (
        raw_server(handler) as url,
        CallConnection(url, rate=RATE, on_frame=on_frame) as conn,
    ):
        await asyncio.wait_for(got_one.wait(), timeout=TIMEOUT)
        assert not conn.closed.is_set()
    assert len(received) == 1
    assert isinstance(received[0], InputAudioRawFrame)
    assert received[0].audio == pcm


@pytest.mark.asyncio
async def test_a_flood_does_not_disturb_our_pace() -> None:
    n_flood = 3000
    serializer = ProtobufFrameSerializer()
    payloads = [
        await _serialize_audio(i.to_bytes(4, "little"), serializer=serializer)
        for i in range(n_flood)
    ]
    received: list[int] = []
    all_received = asyncio.Event()

    def on_frame(frame: Frame, _t: float) -> None:
        if isinstance(frame, InputAudioRawFrame):
            received.append(int.from_bytes(frame.audio, "little"))
            if len(received) >= n_flood:
                all_received.set()

    async def handler(ws: ServerConnection) -> None:
        for payload in payloads:
            await ws.send(payload)
        with contextlib.suppress(ConnectionClosed):
            async for _ in ws:
                pass

    async with (
        raw_server(handler, max_queue=None) as url,
        CallConnection(url, rate=RATE, on_frame=on_frame) as conn,
    ):
        times = await _send_n(conn, 40)
        await asyncio.wait_for(all_received.wait(), timeout=5.0)
    assert received == list(range(n_flood))
    _assert_pace(times, 40)


@pytest.mark.asyncio
async def test_talking_and_listening_at_once() -> None:
    pieces = [i.to_bytes(2, "little") * 640 for i in range(75)]
    clip = b"".join(pieces)
    serializer = ProtobufFrameSerializer()
    payloads = [
        await _serialize_audio(piece, serializer=serializer) for piece in pieces
    ]
    heard: list[bytes] = []
    heard_bytes = 0
    greeting_done = asyncio.Event()
    received_count = 0

    def on_frame(frame: Frame, _t: float) -> None:
        nonlocal heard_bytes
        if not isinstance(frame, InputAudioRawFrame):
            return
        heard.append(frame.audio)
        heard_bytes += len(frame.audio)
        if heard_bytes >= len(clip):
            greeting_done.set()

    async def reader(ws: ServerConnection) -> None:
        nonlocal received_count
        with contextlib.suppress(ConnectionClosed):
            async for msg in ws:
                received_count += isinstance(msg, bytes)

    async def handler(ws: ServerConnection) -> None:
        await asyncio.gather(_send_paced(ws, payloads), reader(ws))

    async with (
        raw_server(handler, max_queue=None) as url,
        CallConnection(url, rate=RATE, on_frame=on_frame) as conn,
    ):
        times = await _send_n(conn, 94)
        await asyncio.wait_for(greeting_done.wait(), timeout=TIMEOUT)
        assert await _wait_until(lambda: received_count >= 94)
    assert b"".join(heard) == clip
    assert received_count == 94
    _assert_pace(times, 94)


@pytest.mark.asyncio
async def test_a_short_stall_is_caught_up() -> None:
    frames = [i.to_bytes(4, "little") + bytes(FRAME_BYTES - 4) for i in range(60)]
    async with (
        MockTarget() as target,
        CallConnection(target.url(), rate=RATE, on_frame=_noop) as conn,
    ):
        times: list[float] = []
        for i, frame in enumerate(frames):
            if i == 20:
                time.sleep(0.15)  # noqa: ASYNC251
            times.append(await conn.send_frame(frame))
        assert await _wait_until(lambda: len(target.calls[0].audio) >= 60)
    _assert_pace(times, 60)
    assert [a.pcm for a in target.calls[0].audio] == frames


@pytest.mark.asyncio
async def test_two_senders_share_one_clock() -> None:
    async with (
        MockTarget() as target,
        CallConnection(target.url(), rate=RATE, on_frame=_noop) as conn,
    ):
        first, second = await asyncio.gather(_send_n(conn, 20), _send_n(conn, 20))
        assert await _wait_until(lambda: len(target.calls[0].audio) >= 40)
    _assert_pace(sorted(first + second), 40)
    assert len(target.calls[0].audio) == 40


@pytest.mark.asyncio
async def test_cancelling_a_call_closes_it() -> None:
    started = asyncio.Event()
    conns: list[CallConnection] = []

    async def talk(url: str) -> None:
        async with CallConnection(url, rate=RATE, on_frame=_noop) as conn:
            conns.append(conn)
            started.set()
            while True:
                await conn.send_frame(SILENT_FRAME)

    async with MockTarget() as target:
        task = asyncio.create_task(talk(target.url()))
        await asyncio.wait_for(started.wait(), timeout=TIMEOUT)
        await asyncio.sleep(0.1)
        cancelling = time.monotonic()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=TIMEOUT)
        elapsed = time.monotonic() - cancelling
        assert target._server is not None
        assert await _wait_until(lambda: not target._server.connections)
    assert elapsed < 1.0
    assert conns[0].closed.is_set()


@pytest.mark.asyncio
async def test_sending_after_leaving_raises() -> None:
    async with MockTarget() as target:
        async with CallConnection(target.url(), rate=RATE, on_frame=_noop) as conn:
            await conn.send_frame(SILENT_FRAME)
        with pytest.raises(CallClosed):
            await conn.send_frame(SILENT_FRAME)


@pytest.mark.asyncio
async def test_no_callback_after_leaving() -> None:
    payload = await _serialize_audio(b"\x01\x00" * 640)
    count = 0

    def on_frame(_frame: Frame, _t: float) -> None:
        nonlocal count
        count += 1

    async def handler(ws: ServerConnection) -> None:
        await _send_paced(ws, itertools.repeat(payload))

    async with raw_server(handler) as url:
        async with CallConnection(url, rate=RATE, on_frame=on_frame):
            await asyncio.sleep(0.2)
        count_on_exit = count
        await asyncio.sleep(0.3)
    assert count_on_exit > 0
    assert count == count_on_exit


@pytest.mark.asyncio
async def test_no_tasks_left_behind() -> None:
    before = asyncio.all_tasks()
    async with MockTarget() as target:
        for _ in range(5):
            async with CallConnection(target.url(), rate=RATE, on_frame=_noop) as conn:
                await conn.send_frame(SILENT_FRAME)
    assert await _wait_until(lambda: asyncio.all_tasks() == before)
