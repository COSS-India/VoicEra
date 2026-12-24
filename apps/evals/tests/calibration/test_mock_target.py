"""Tests for the mock VoicEra WebSocket target."""

from __future__ import annotations

import asyncio

import pytest
from pipecat.frames.frames import (
    Frame,
    InputAudioRawFrame,
    OutputAudioRawFrame,
    TextFrame,
)
from pipecat.serializers.protobuf import ProtobufFrameSerializer
from websockets.asyncio.client import connect

from apps.evals.calibration.mock_target import MockTarget

TIMEOUT = 1.0


async def pack(frame: Frame) -> bytes:
    data = await ProtobufFrameSerializer().serialize(frame)
    assert isinstance(data, bytes)
    return data


@pytest.mark.asyncio
async def test_records_audio_and_path() -> None:
    path = "/agent/org/agent?call_id=rec1"
    chunks = [b"\x01\x02", b"\x03\x04", b"\x05\x06"]
    async with (
        MockTarget() as target,
        connect(target.url(path), open_timeout=TIMEOUT, close_timeout=TIMEOUT) as ws,
    ):
        for pcm in chunks:
            await ws.send(await pack(OutputAudioRawFrame(pcm, 16000, 1)))
    assert len(target.calls) == 1
    call = target.calls[0]
    assert call.path == path
    assert [a.pcm for a in call.audio] == chunks
    assert [a.rate for a in call.audio] == [16000, 16000, 16000]
    times = [a.t for a in call.audio]
    assert times == sorted(times)


@pytest.mark.asyncio
async def test_sends_on_connect_messages_in_order() -> None:
    pcm = b"\x10\x20\x30\x40"
    serializer = ProtobufFrameSerializer()
    async with (
        MockTarget(
            on_connect=[OutputAudioRawFrame(pcm, 16000, 1), b"\xff\xff"]
        ) as target,
        connect(target.url(), open_timeout=TIMEOUT, close_timeout=TIMEOUT) as ws,
    ):
        first = await asyncio.wait_for(ws.recv(), timeout=TIMEOUT)
        second = await asyncio.wait_for(ws.recv(), timeout=TIMEOUT)
    frame = await serializer.deserialize(first)
    assert isinstance(frame, InputAudioRawFrame)
    assert (frame.audio, frame.sample_rate) == (pcm, 16000)
    assert second == b"\xff\xff"


@pytest.mark.asyncio
async def test_hangs_up_after_n_audio_frames() -> None:
    async with (
        MockTarget(hang_up_after=2) as target,
        connect(target.url(), open_timeout=TIMEOUT, close_timeout=TIMEOUT) as ws,
    ):
        await ws.send(await pack(OutputAudioRawFrame(b"\x00\x01", 16000, 1)))
        await ws.send(await pack(OutputAudioRawFrame(b"\x02\x03", 16000, 1)))
        await asyncio.wait_for(ws.wait_closed(), timeout=TIMEOUT)
        assert ws.close_code == 1000


@pytest.mark.asyncio
async def test_keeps_calls_apart() -> None:
    p1, p2 = "/agent/a/1?call_id=1", "/agent/b/2?call_id=2"
    a1, a2 = b"\x01\x01", b"\x02\x02"
    b1, b2 = b"\x0a\x0a", b"\x0b\x0b"
    async with (
        MockTarget() as target,
        connect(target.url(p1), open_timeout=TIMEOUT, close_timeout=TIMEOUT) as ws1,
        connect(target.url(p2), open_timeout=TIMEOUT, close_timeout=TIMEOUT) as ws2,
    ):
        await ws1.send(await pack(OutputAudioRawFrame(a1, 16000, 1)))
        await ws2.send(await pack(OutputAudioRawFrame(b1, 16000, 1)))
        await ws1.send(await pack(OutputAudioRawFrame(a2, 16000, 1)))
        await ws2.send(await pack(OutputAudioRawFrame(b2, 16000, 1)))
    assert len(target.calls) == 2
    by_path = {c.path: [a.pcm for a in c.audio] for c in target.calls}
    assert by_path == {p1: [a1, a2], p2: [b1, b2]}


@pytest.mark.asyncio
async def test_ignores_messages_that_are_not_audio() -> None:
    pcm = b"\xaa\xbb"
    async with (
        MockTarget() as target,
        connect(target.url(), open_timeout=TIMEOUT, close_timeout=TIMEOUT) as ws,
    ):
        await ws.send(b"\xff\xff")
        await ws.send(await pack(TextFrame("hi")))
        await ws.send(await pack(OutputAudioRawFrame(pcm, 16000, 1)))
        pong = await ws.ping()
        await asyncio.wait_for(pong, timeout=TIMEOUT)
        assert ws.close_code is None
    assert len(target.calls) == 1
    assert [a.pcm for a in target.calls[0].audio] == [pcm]
