"""Behaviour tests for the mock VoicEra WebSocket target."""

from __future__ import annotations

import asyncio
import math
import struct
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

import pytest
from pipecat.frames.frames import Frame, InputAudioRawFrame

from apps.evals.calibration.mock_target import MockBehaviour, MockTarget, tone
from apps.evals.caller.client import FRAME_SAMPLES, CallConnection

RATE = 16000
FRAME_S = FRAME_SAMPLES / RATE
TOL = 0.1
TIMEOUT = 2.0
LOUD_SAMPLE = 16000
BOT_PIECE_SAMPLES = 640
BOT_PIECE_BYTES = BOT_PIECE_SAMPLES * 2
_DEFAULT_BEHAVIOUR = MockBehaviour()


def _const_frame(sample: int) -> bytes:
    return struct.pack("<h", sample) * FRAME_SAMPLES


def _piece_end(piece: tuple[float, bytes]) -> float:
    t, pcm = piece
    return t + len(pcm) / (2 * RATE)


class _Session:
    def __init__(
        self,
        conn: CallConnection,
        heard: list[tuple[float, bytes]],
        target: MockTarget,
        connected_at: float,
    ) -> None:
        self.conn = conn
        self.heard = heard
        self.target = target
        self.connected_at = connected_at

    async def send_level(self, seconds: float, sample: int) -> tuple[float, float]:
        n = max(1, math.ceil(seconds / FRAME_S))
        frame = _const_frame(sample)
        times = [await self.conn.send_frame(frame) for _ in range(n)]
        return times[0], times[-1] + FRAME_S

    async def speak(
        self, seconds: float, sample: int = LOUD_SAMPLE
    ) -> tuple[float, float]:
        return await self.send_level(seconds, sample)

    async def silence(self, seconds: float) -> tuple[float, float]:
        return await self.send_level(seconds, 0)

    def pcm(self, start: int = 0) -> bytes:
        return b"".join(chunk for _, chunk in self.heard[start:])

    async def wait_until(
        self, predicate: Callable[[], bool], timeout: float = TIMEOUT
    ) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return
            await asyncio.sleep(0.01)
        assert predicate(), f"timed out after {timeout}s"

    async def wait_bytes(
        self, n_bytes: int, *, start: int = 0, timeout: float = TIMEOUT
    ) -> None:
        needed = max(n_bytes, 1)
        await self.wait_until(
            lambda: sum(len(chunk) for _, chunk in self.heard[start:]) >= needed,
            timeout=timeout,
        )


def _recorder(heard: list[tuple[float, bytes]]) -> Callable[[Frame, float], None]:
    def on_frame(frame: Frame, t: float) -> None:
        if isinstance(frame, InputAudioRawFrame):
            heard.append((t, frame.audio))

    return on_frame


@asynccontextmanager
async def _open_call(
    target: MockTarget,
    path: str = "/agent/org/agent?call_id=c1",
    *,
    rate: int = RATE,
) -> AsyncIterator[_Session]:
    heard: list[tuple[float, bytes]] = []
    async with CallConnection(
        target.url(path), rate=rate, on_frame=_recorder(heard)
    ) as conn:
        yield _Session(conn, heard, target, time.monotonic())


@asynccontextmanager
async def call(
    behaviour: MockBehaviour = _DEFAULT_BEHAVIOUR,
    *,
    rate: int = RATE,
) -> AsyncIterator[_Session]:
    async with (
        MockTarget(behaviour=behaviour) as target,
        _open_call(target, rate=rate) as session,
    ):
        yield session


def test_tone() -> None:
    pcm = tone(0.5, 16000)
    assert len(pcm) == 16000
    samples = struct.unpack(f"<{len(pcm) // 2}h", pcm)
    assert max(abs(s) for s in samples) == pytest.approx(16384, rel=0.05)
    assert any(abs(s) > 327 for s in samples[:10])
    assert pcm == tone(0.5, 16000)
    assert len(tone(0.5, 8000)) == 8000


@pytest.mark.asyncio
async def test_greeting_plays_after_its_delay() -> None:
    clip = tone(0.2)
    async with call(MockBehaviour(greeting=clip, greeting_delay_s=0.3)) as s:
        await s.wait_bytes(len(clip))
        assert s.heard[0][0] - s.connected_at == pytest.approx(0.3, abs=TOL)
        assert s.pcm() == clip
        spoken = s.target.calls[0].spoken
        assert len(spoken) == 1
        assert spoken[0].kind == "greeting"


@pytest.mark.asyncio
async def test_spoken_records_greeting_cut_off_by_caller_hang_up() -> None:
    async with call(MockBehaviour(greeting=tone(1.5))) as s:
        await s.wait_bytes(1)
        await asyncio.sleep(0.3)
    spoken = s.target.calls[0].spoken
    assert len(spoken) == 1
    assert spoken[0].kind == "greeting"
    assert 0.1 < spoken[0].end - spoken[0].start < 0.6


@pytest.mark.asyncio
async def test_spoken_records_greeting_cut_off_by_hang_up_after() -> None:
    async with (
        MockTarget(
            behaviour=MockBehaviour(greeting=tone(1.5)),
            hang_up_after=1,
        ) as target,
        _open_call(target) as s,
    ):
        await s.wait_bytes(1)
        await asyncio.sleep(0.3)
        await s.conn.send_frame(_const_frame(0))
        await asyncio.wait_for(s.conn.closed.wait(), timeout=TIMEOUT)
    spoken = target.calls[0].spoken
    assert len(spoken) == 1
    assert spoken[0].kind == "greeting"
    assert 0.1 < spoken[0].end - spoken[0].start < 0.6


@pytest.mark.asyncio
async def test_bot_audio_is_paced_in_real_time() -> None:
    clip = tone(0.6)
    async with call(MockBehaviour(greeting=clip)) as s:
        await s.wait_bytes(len(clip))
        assert len(s.heard) >= 2
        assert all(len(p) == BOT_PIECE_BYTES for _, p in s.heard[:-1])
        assert 0 < len(s.heard[-1][1]) <= BOT_PIECE_BYTES
        assert s.heard[-1][0] - s.heard[0][0] == pytest.approx(0.56, abs=TOL)


@pytest.mark.asyncio
async def test_no_greeting_by_default() -> None:
    async with call() as s:
        await asyncio.sleep(0.4)
        assert s.heard == []
        assert s.target.calls[0].spoken == []


async def _check_reply_delay(delay: float) -> None:
    clip = tone(0.2)
    async with call(MockBehaviour(reply=clip, reply_delays_s=(delay,))) as s:
        _, end = await s.speak(0.2)
        await s.silence(0.2)
        await s.wait_bytes(len(clip), timeout=delay + 1.0)
        assert s.heard[0][0] - end == pytest.approx(delay, abs=TOL)
        assert s.pcm() == clip
        spoken = s.target.calls[0].spoken
        assert len(spoken) == 1
        assert spoken[0].kind == "reply"
        assert spoken[0].caller_end is not None
        assert spoken[0].start - spoken[0].caller_end == pytest.approx(delay, abs=0.03)


@pytest.mark.asyncio
async def test_reply_comes_after_the_configured_delay() -> None:
    await asyncio.gather(*(_check_reply_delay(d) for d in (0.5, 1.0, 2.0, 4.0)))


@pytest.mark.asyncio
async def test_reply_does_not_need_silence_frames() -> None:
    clip = tone(0.2)
    async with call(MockBehaviour(reply=clip, reply_delays_s=(0.3,))) as s:
        _, end = await s.speak(0.2)
        await s.wait_bytes(len(clip))
        assert s.heard[0][0] - end == pytest.approx(0.3, abs=TOL)
        assert s.pcm() == clip


@pytest.mark.asyncio
async def test_a_short_pause_does_not_trigger_a_reply() -> None:
    clip = tone(0.2)
    async with call(MockBehaviour(reply=clip, reply_delays_s=(0.5,))) as s:
        await s.speak(0.2)
        await s.silence(0.2)
        _, end = await s.speak(0.2)
        await s.wait_bytes(len(clip))
        assert s.heard[0][0] - end == pytest.approx(0.5, abs=TOL)
        assert s.pcm() == clip
        assert len(s.target.calls[0].spoken) == 1


@pytest.mark.asyncio
async def test_quiet_noise_is_not_speech() -> None:
    clip = tone(0.2)
    async with call(MockBehaviour(reply=clip, reply_delays_s=(0.3,))) as s:
        await s.send_level(0.3, 300)
        await asyncio.sleep(0.6)
        assert s.heard == []


@pytest.mark.asyncio
async def test_reply_delays_are_used_in_turn() -> None:
    clip = tone(0.2)
    async with call(MockBehaviour(reply=clip, reply_delays_s=(0.3, 0.6))) as s:
        for expected in (0.3, 0.6, 0.3):
            start_idx = len(s.heard)
            _, end = await s.speak(0.2)
            await s.wait_bytes(len(clip), start=start_idx)
            assert s.heard[start_idx][0] - end == pytest.approx(expected, abs=TOL)
            assert s.pcm(start_idx) == clip


@pytest.mark.asyncio
async def test_never_replies_without_a_clip() -> None:
    async with call(MockBehaviour(reply_delays_s=(0.2,))) as s:
        await s.speak(0.2)
        await asyncio.sleep(0.5)
        assert s.heard == []


@pytest.mark.asyncio
async def test_bot_stops_when_talked_over() -> None:
    clip = tone(1.5)
    async with call(MockBehaviour(greeting=clip, stop_delay_s=0.3)) as s:
        await asyncio.sleep(0.4)
        talk_start, _ = await s.speak(0.2)
        await asyncio.sleep(0.5)
        assert s.heard
        last_end = _piece_end(s.heard[-1])
        assert last_end - talk_start == pytest.approx(0.3, abs=TOL)
        heard_pcm = s.pcm()
        assert 0 < len(heard_pcm) < len(clip)
        assert clip.startswith(heard_pcm)
        spoken = s.target.calls[0].spoken
        assert len(spoken) == 1
        assert spoken[0].end == pytest.approx(last_end, abs=TOL)


@pytest.mark.asyncio
async def test_bot_keeps_talking_when_talk_over_is_ignored() -> None:
    greeting = tone(1.5)
    reply = tone(0.2)
    behaviour = MockBehaviour(
        greeting=greeting,
        reply=reply,
        reply_delays_s=(0.2,),
        stop_delay_s=None,
    )
    async with call(behaviour) as s:
        await asyncio.sleep(0.4)
        await s.speak(0.2)
        await s.wait_bytes(len(greeting) + len(reply), timeout=3.0)
        assert s.pcm() == greeting + reply
        spoken = s.target.calls[0].spoken
        assert [sp.kind for sp in spoken] == ["greeting", "reply"]
        assert spoken[1].start >= spoken[0].end


@pytest.mark.asyncio
async def test_reply_follows_an_interruption() -> None:
    greeting = tone(1.5)
    reply = tone(0.2)
    behaviour = MockBehaviour(
        greeting=greeting,
        stop_delay_s=0.2,
        reply=reply,
        reply_delays_s=(0.4,),
    )
    async with call(behaviour) as s:
        await s.wait_bytes(1)
        _, talk_end = await s.speak(0.3)
        await s.wait_until(
            lambda: (
                sum(len(p) for t, p in s.heard if t > talk_end + 0.1)
                >= max(len(reply), 1)
            ),
        )
        reply_pieces = [(t, p) for t, p in s.heard if t > talk_end + 0.1]
        assert reply_pieces[0][0] - talk_end == pytest.approx(0.4, abs=TOL)
        assert b"".join(p for _, p in reply_pieces) == reply


@pytest.mark.asyncio
async def test_prompt_after_silence() -> None:
    clip = tone(0.2)
    async with call(MockBehaviour(prompt=clip, prompt_after_s=0.4)) as s:
        await s.wait_bytes(len(clip))
        assert s.heard[0][0] - s.connected_at == pytest.approx(0.4, abs=TOL)
        assert s.pcm() == clip
        await asyncio.sleep(0.8)
        assert s.pcm() == clip
        assert [sp.kind for sp in s.target.calls[0].spoken] == ["prompt"]


@pytest.mark.asyncio
async def test_caller_speech_restarts_the_silence_clock() -> None:
    clip = tone(0.2)
    async with call(MockBehaviour(prompt=clip, prompt_after_s=0.5)) as s:
        await asyncio.sleep(0.3)
        _, end = await s.speak(0.2)
        await s.wait_bytes(len(clip))
        assert s.heard[0][0] - end == pytest.approx(0.5, abs=TOL)
        assert s.pcm() == clip


@pytest.mark.asyncio
async def test_hang_up_after_silence() -> None:
    greeting = tone(0.2)
    async with call(MockBehaviour(greeting=greeting, hang_up_after_s=0.4)) as s:
        await s.wait_bytes(len(greeting))
        greeting_end = _piece_end(s.heard[-1])
        await asyncio.wait_for(s.conn.closed.wait(), timeout=TIMEOUT)
        closed_at = time.monotonic()
        assert s.conn.close_code == 1000
        assert closed_at - greeting_end == pytest.approx(0.4, abs=TOL)
        assert s.target.calls[0].hung_up_at is not None


@pytest.mark.asyncio
async def test_prompt_then_hang_up() -> None:
    clip = tone(0.2)
    behaviour = MockBehaviour(prompt=clip, prompt_after_s=0.3, hang_up_after_s=0.8)
    async with call(behaviour) as s:
        await s.wait_bytes(len(clip))
        assert s.heard[0][0] - s.connected_at == pytest.approx(0.3, abs=TOL)
        assert not s.conn.closed.is_set()
        await asyncio.wait_for(s.conn.closed.wait(), timeout=TIMEOUT)
        closed_at = time.monotonic()
        assert s.conn.close_code == 1000
        assert closed_at - s.connected_at == pytest.approx(0.8, abs=TOL)
