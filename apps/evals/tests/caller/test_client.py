"""Tests for the WebSocket caller client."""

from __future__ import annotations

import asyncio
import itertools
import socket
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from pipecat.frames.frames import (
    Frame,
    InputAudioRawFrame,
    OutputAudioRawFrame,
    TextFrame,
)

from apps.evals.calibration.mock_target import MockTarget, ReceivedAudio
from apps.evals.caller.client import (
    FRAME_SAMPLES,
    CallClosed,
    CallConnection,
    ConnectFailed,
    split_frames,
)

TIMEOUT = 1.0
FRAME_BYTES = FRAME_SAMPLES * 2
SILENT_FRAME = b"\x00" * FRAME_BYTES


def _noop(frame: Frame, t: float) -> None:
    pass


async def _wait_audio(
    target: MockTarget, expected: int, timeout: float = TIMEOUT
) -> list[ReceivedAudio]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if target.calls and len(target.calls[0].audio) >= expected:
            return target.calls[0].audio
        await asyncio.sleep(0.01)
    return target.calls[0].audio if target.calls else []


def test_split_frames_pads_the_last_frame() -> None:
    pcm = b"\x01\x02" * 700
    frames = split_frames(pcm)
    assert len(frames) == 2
    assert all(len(f) == FRAME_BYTES for f in frames)
    assert b"".join(frames) == pcm + b"\x00" * (2 * FRAME_BYTES - len(pcm))
    assert split_frames(b"") == []


@pytest.mark.parametrize("rate", [16000, 8000])
@pytest.mark.asyncio
async def test_audio_arrives_intact_at_real_time(rate: int) -> None:
    n_frames = round(1.6 * rate / FRAME_SAMPLES)
    frames = [
        i.to_bytes(2, "little") + bytes((i + j) % 251 for j in range(FRAME_BYTES - 2))
        for i in range(n_frames)
    ]
    async with (
        MockTarget() as target,
        CallConnection(target.url(), rate=rate, on_frame=_noop) as conn,
    ):
        for frame in frames:
            await conn.send_frame(frame)
        received = await _wait_audio(target, n_frames)
    assert len(received) == n_frames
    assert b"".join(a.pcm for a in received) == b"".join(frames)
    assert all(len(a.pcm) == FRAME_BYTES for a in received)
    assert all(a.rate == rate for a in received)
    expected_span = (n_frames - 1) * FRAME_SAMPLES / rate
    actual_span = received[-1].t - received[0].t
    assert actual_span == pytest.approx(expected_span, rel=0.05)


@pytest.mark.asyncio
async def test_send_frame_returns_send_times() -> None:
    async with (
        MockTarget() as target,
        CallConnection(target.url(), rate=16000, on_frame=_noop) as conn,
    ):
        before = time.monotonic()
        times = [await conn.send_frame(SILENT_FRAME) for _ in range(5)]
        after = time.monotonic()
    assert all(a < b for a, b in itertools.pairwise(times))
    assert before <= times[0]
    assert times[-1] <= after


@pytest.mark.asyncio
async def test_a_pause_is_not_followed_by_a_burst() -> None:
    async with (
        MockTarget() as target,
        CallConnection(target.url(), rate=16000, on_frame=_noop) as conn,
    ):
        await conn.send_frame(SILENT_FRAME)
        await asyncio.sleep(0.5)
        times = [await conn.send_frame(SILENT_FRAME) for _ in range(10)]
    assert times[-1] - times[0] >= 0.95 * 9 * 0.032


@pytest.mark.asyncio
async def test_received_frames_reach_the_callback() -> None:
    pcm = b"\x10\x20\x30\x40"
    received: list[tuple[Frame, float]] = []
    done = asyncio.Event()

    def on_frame(frame: Frame, t: float) -> None:
        received.append((frame, t))
        if len(received) >= 2:
            done.set()

    before = time.monotonic()
    async with (
        MockTarget(
            on_connect=[OutputAudioRawFrame(pcm, 16000, 1), TextFrame("namaste")]
        ) as target,
        CallConnection(target.url(), rate=16000, on_frame=on_frame),
    ):
        await asyncio.wait_for(done.wait(), timeout=TIMEOUT)
    after = time.monotonic()
    assert len(received) == 2
    first, t0 = received[0]
    second, t1 = received[1]
    assert isinstance(first, InputAudioRawFrame)
    assert (first.audio, first.sample_rate) == (pcm, 16000)
    assert isinstance(second, TextFrame)
    assert second.text == "namaste"
    assert before <= t0 <= t1 <= after


@pytest.mark.asyncio
async def test_unreadable_message_is_skipped() -> None:
    pcm = b"\xaa\xbb\xcc\xdd"
    received: list[tuple[Frame, float]] = []
    got_one = asyncio.Event()

    def on_frame(frame: Frame, t: float) -> None:
        received.append((frame, t))
        got_one.set()

    async with (
        MockTarget(
            on_connect=[b"\xff\xff", OutputAudioRawFrame(pcm, 16000, 1)]
        ) as target,
        CallConnection(target.url(), rate=16000, on_frame=on_frame) as conn,
    ):
        await asyncio.wait_for(got_one.wait(), timeout=TIMEOUT)
        assert not conn.closed.is_set()
    assert len(received) == 1
    frame, _ = received[0]
    assert isinstance(frame, InputAudioRawFrame)
    assert (frame.audio, frame.sample_rate) == (pcm, 16000)


@pytest.mark.asyncio
async def test_hang_up_is_seen() -> None:
    async with (
        MockTarget(hang_up_after=2) as target,
        CallConnection(target.url(), rate=16000, on_frame=_noop) as conn,
    ):
        await conn.send_frame(SILENT_FRAME)
        await conn.send_frame(SILENT_FRAME)
        await asyncio.wait_for(conn.closed.wait(), timeout=TIMEOUT)
        assert conn.close_code == 1000
        with pytest.raises(CallClosed):
            await conn.send_frame(SILENT_FRAME)


@pytest.mark.asyncio
async def test_refused_connection_raises() -> None:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with pytest.raises(ConnectFailed):
        async with CallConnection(
            f"ws://127.0.0.1:{port}/agent", rate=16000, on_frame=_noop
        ):
            pass


@pytest.mark.asyncio
async def test_connect_timeout_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _timeout(*args: object, **kwargs: object) -> object:
        raise TimeoutError

    monkeypatch.setattr(
        "pipecat.transports.websocket.client.websocket_connect",
        _timeout,
    )
    with pytest.raises(ConnectFailed):
        async with (
            MockTarget() as target,
            CallConnection(target.url(), rate=16000, on_frame=_noop),
        ):
            pass


@pytest.mark.asyncio
async def test_wrong_frame_size_is_refused() -> None:
    async with (
        MockTarget() as target,
        CallConnection(target.url(), rate=16000, on_frame=_noop) as conn,
    ):
        with pytest.raises(ValueError):
            await conn.send_frame(b"\x00" * 1000)
    assert len(target.calls) == 1
    assert target.calls[0].audio == []


def _fail(frame: Frame, t: float) -> None:
    raise KeyError("recorder")


@asynccontextmanager
async def _failed_call() -> AsyncIterator[CallConnection]:
    async with (
        MockTarget(on_connect=[OutputAudioRawFrame(SILENT_FRAME, 16000, 1)]) as target,
        CallConnection(target.url(), rate=16000, on_frame=_fail) as conn,
    ):
        await asyncio.wait_for(conn.closed.wait(), timeout=TIMEOUT)
        yield conn


@pytest.mark.asyncio
async def test_callback_error_reaches_the_sender() -> None:
    with pytest.raises(KeyError, match="recorder"):
        async with _failed_call() as conn:
            with pytest.raises(KeyError, match="recorder"):
                await conn.send_frame(SILENT_FRAME)


@pytest.mark.asyncio
async def test_callback_error_is_raised_on_exit() -> None:
    with pytest.raises(KeyError, match="recorder"):
        async with _failed_call():
            pass


@pytest.mark.asyncio
async def test_callback_error_does_not_hide_the_body_error() -> None:
    with pytest.raises(RuntimeError, match="body"):
        async with _failed_call():
            raise RuntimeError("body")


@pytest.mark.asyncio
async def test_callback_is_not_called_again_after_it_fails() -> None:
    calls = 0

    def on_frame(frame: Frame, t: float) -> None:
        nonlocal calls
        calls += 1
        raise KeyError("recorder")

    with pytest.raises(KeyError, match="recorder"):
        async with (
            MockTarget(
                on_connect=[OutputAudioRawFrame(SILENT_FRAME, 16000, 1)] * 3
            ) as target,
            CallConnection(target.url(), rate=16000, on_frame=on_frame) as conn,
        ):
            await asyncio.wait_for(conn.closed.wait(), timeout=TIMEOUT)
            await asyncio.sleep(0.1)
    assert calls == 1


@pytest.mark.asyncio
async def test_closed_is_set_when_we_end_the_call() -> None:
    async with (
        MockTarget() as target,
        CallConnection(target.url(), rate=16000, on_frame=_noop) as conn,
    ):
        waiter = asyncio.create_task(conn.closed.wait())
        await asyncio.sleep(0)
    await asyncio.wait_for(waiter, timeout=TIMEOUT)
    assert conn.closed.is_set()
    assert conn.close_code is None
