"""Behaviour tests for the mock VoicEra WebSocket target."""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import math
import struct
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

import pytest
from pipecat.frames.frames import (
    Frame,
    InputAudioRawFrame,
    InputTransportMessageFrame,
    InterruptionFrame,
    OutputAudioRawFrame,
)
from pipecat.serializers.protobuf import ProtobufFrameSerializer
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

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
    ) -> None:
        self.conn = conn
        self.heard = heard
        self.interruptions: list[float] = []
        self.messages: list[tuple[float, str]] = []
        self.events: list[str] = []
        self.target = target
        self.connected_at = time.monotonic()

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


def _recorder(
    heard: list[tuple[float, bytes]],
    interruptions: list[float],
    messages: list[tuple[float, str]],
    events: list[str],
) -> Callable[[Frame, float], None]:
    def on_frame(frame: Frame, t: float) -> None:
        if isinstance(frame, InputAudioRawFrame):
            heard.append((t, frame.audio))
            events.append("audio")
        elif isinstance(frame, InterruptionFrame):
            interruptions.append(t)
            events.append("interruption")
        elif isinstance(frame, InputTransportMessageFrame) and isinstance(
            frame.message, dict
        ):
            msg_type = frame.message.get("type")
            if isinstance(msg_type, str):
                messages.append((t, msg_type))
                events.append(msg_type)

    return on_frame


@asynccontextmanager
async def _open_call(
    target: MockTarget,
    path: str = "/agent/org/agent?call_id=c1",
    *,
    rate: int = RATE,
) -> AsyncIterator[_Session]:
    heard: list[tuple[float, bytes]] = []
    interruptions: list[float] = []
    messages: list[tuple[float, str]] = []
    events: list[str] = []
    async with CallConnection(
        target.url(path),
        rate=rate,
        on_frame=_recorder(heard, interruptions, messages, events),
    ) as conn:
        session = _Session(conn, heard, target)
        session.interruptions = interruptions
        session.messages = messages
        session.events = events
        yield session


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


@pytest.mark.asyncio
async def test_caller_hang_up_ends_the_call_cleanly() -> None:
    before_tasks = set(asyncio.all_tasks())
    target = MockTarget(behaviour=MockBehaviour(greeting=tone(1.5)))
    await target.__aenter__()
    try:
        async with _open_call(target):
            await asyncio.sleep(0.2)
        t0 = time.monotonic()
    finally:
        await target.__aexit__(None, None, None)
    assert time.monotonic() - t0 < 1.0
    await asyncio.sleep(0)
    assert set(asyncio.all_tasks()) <= before_tasks


@pytest.mark.asyncio
async def test_fifty_calls_at_once() -> None:
    clip = tone(0.2)
    n_calls = 50

    async def one_call(target: MockTarget, idx: int) -> tuple[str, bytes]:
        path = f"/agent/org/agent?call_id=c{idx}"
        sample = 1000 + idx * 200
        async with _open_call(target, path) as s:
            _, end = await s.speak(0.3, sample=sample)
            await s.wait_bytes(len(clip))
            assert s.heard[0][0] - end == pytest.approx(0.5, abs=TOL)
            assert s.pcm() == clip
            return path, _const_frame(sample)

    async with MockTarget(
        behaviour=MockBehaviour(reply=clip, reply_delays_s=(0.5,))
    ) as target:
        expected = dict(
            await asyncio.gather(*(one_call(target, i) for i in range(n_calls)))
        )

    assert len(target.calls) == n_calls
    by_path = {c.path: c for c in target.calls}
    assert set(by_path) == set(expected)
    for path, frame in expected.items():
        c = by_path[path]
        assert c.audio
        assert all(a.pcm == frame for a in c.audio)
        assert len(c.spoken) == 1


@pytest.mark.asyncio
async def test_nothing_is_recorded_after_the_hang_up() -> None:
    payload = await ProtobufFrameSerializer().serialize(
        OutputAudioRawFrame(_const_frame(LOUD_SAMPLE), RATE, 1)
    )
    assert payload is not None
    async with MockTarget(hang_up_after=2) as target, connect(target.url()) as ws:
        with contextlib.suppress(ConnectionClosed):
            for _ in range(20):
                await ws.send(payload)
        await asyncio.wait_for(ws.wait_closed(), timeout=TIMEOUT)
    assert len(target.calls[0].audio) == 2


@pytest.mark.asyncio
async def test_caller_end_uses_the_callers_own_rate() -> None:
    clip = tone(0.2)
    behaviour = MockBehaviour(rate=16000, reply=clip, reply_delays_s=(0.3,))
    async with call(behaviour, rate=8000) as s:
        frame = _const_frame(LOUD_SAMPLE)
        for _ in range(3):
            await s.conn.send_frame(frame)
        await s.wait_bytes(len(clip))
        c = s.target.calls[0]
        await s.wait_until(lambda: bool(c.spoken))
        assert c.spoken[0].caller_end == pytest.approx(
            c.audio[-1].t + 512 / 8000, abs=0.001
        )


@pytest.mark.asyncio
async def test_two_interruptions_in_one_call() -> None:
    greeting = tone(1.0)
    reply = tone(1.0)
    behaviour = MockBehaviour(
        greeting=greeting,
        reply=reply,
        stop_delay_s=0.2,
        reply_delays_s=(0.3,),
    )
    async with call(behaviour) as s:
        c = s.target.calls[0]
        await s.wait_bytes(1)
        await s.speak(0.2)
        await s.wait_until(
            lambda: (
                bool(c.spoken) and any(t > c.spoken[0].end + 0.1 for t, _ in s.heard)
            )
        )
        await s.speak(0.2)
        await s.wait_until(
            lambda: (
                len(c.spoken) == 3
                and sum(len(p) for t, p in s.heard if t > c.spoken[1].end + 0.1)
                >= len(reply)
            ),
            timeout=3.0,
        )
        assert b"".join(p for t, p in s.heard if t > c.spoken[1].end + 0.1) == reply
        assert [sp.kind for sp in c.spoken] == ["greeting", "reply", "reply"]
        assert c.spoken[0].end - c.spoken[0].start < 0.8
        assert c.spoken[1].end - c.spoken[1].start < 0.8
        assert c.spoken[2].end - c.spoken[2].start == pytest.approx(1.0, abs=0.05)


@pytest.mark.asyncio
async def test_pace_sends_faster_than_real_time() -> None:
    clip = tone(1.0)
    async with call(MockBehaviour(greeting=clip, pace=2.0)) as s:
        await s.wait_bytes(len(clip))
        assert s.heard[-1][0] - s.heard[0][0] == pytest.approx(0.5, abs=TOL)
        assert s.pcm() == clip
        await s.wait_until(lambda: bool(s.target.calls[0].spoken))
        spoken = s.target.calls[0].spoken
        assert len(spoken) == 1
        assert spoken[0].end - spoken[0].start == pytest.approx(1.0, abs=TOL)


@pytest.mark.asyncio
async def test_interruption_frame_sent_when_talked_over_while_sending() -> None:
    clip = tone(1.5)
    async with call(MockBehaviour(greeting=clip, pace=1.0, stop_delay_s=0.3)) as s:
        await s.wait_bytes(1)
        await asyncio.sleep(0.3)
        talk_start, _ = await s.speak(0.2)
        await s.wait_until(lambda: bool(s.interruptions))
        await asyncio.sleep(0.2)
        assert len(s.interruptions) == 1
        assert s.interruptions[0] - talk_start == pytest.approx(0.3, abs=TOL)


@pytest.mark.asyncio
async def test_interruption_after_send_finished_while_still_playing() -> None:
    clip = tone(1.6)
    async with call(MockBehaviour(greeting=clip, pace=4.0, stop_delay_s=0.2)) as s:
        await s.wait_bytes(len(clip))
        remaining = s.heard[0][0] + 0.7 - time.monotonic()
        if remaining > 0:
            await asyncio.sleep(remaining)
        talk_start, _ = await s.speak(0.2)
        await s.wait_until(lambda: bool(s.interruptions))
        await asyncio.sleep(0.2)
        assert len(s.interruptions) == 1
        assert s.interruptions[0] - talk_start == pytest.approx(0.2, abs=TOL)
        spoken = s.target.calls[0].spoken
        assert len(spoken) == 1
        assert spoken[0].end == pytest.approx(s.interruptions[0], abs=TOL)
        assert spoken[0].end - spoken[0].start < 1.3


@pytest.mark.asyncio
async def test_no_interruption_when_stop_delay_is_none() -> None:
    clip = tone(1.0)
    async with call(MockBehaviour(greeting=clip, stop_delay_s=None)) as s:
        await s.wait_bytes(1)
        await asyncio.sleep(0.2)
        await s.speak(0.2)
        await s.wait_bytes(len(clip))
        await asyncio.sleep(0.2)
        assert s.interruptions == []


@pytest.mark.asyncio
async def test_reply_starts_after_post_send_interruption() -> None:
    greeting = tone(1.6)
    reply = tone(0.2)
    behaviour = MockBehaviour(
        greeting=greeting,
        reply=reply,
        pace=4.0,
        stop_delay_s=0.2,
        reply_delays_s=(0.3,),
    )
    async with call(behaviour) as s:
        await s.wait_bytes(len(greeting))
        after_greeting = len(s.heard)
        remaining = s.heard[0][0] + 0.7 - time.monotonic()
        if remaining > 0:
            await asyncio.sleep(remaining)
        _, talk_end = await s.speak(0.2)
        await s.wait_bytes(len(reply), start=after_greeting)
        assert s.heard[after_greeting][0] - talk_end == pytest.approx(0.3, abs=TOL)
        assert s.pcm(after_greeting) == reply
        assert s.heard[after_greeting][0] - s.heard[0][0] < 1.5


@pytest.mark.asyncio
async def test_no_speaking_messages_by_default() -> None:
    clip = tone(0.2)
    async with call(MockBehaviour(greeting=clip)) as s:
        await s.wait_bytes(len(clip))
        await asyncio.sleep(0.3)
        assert s.messages == []


@pytest.mark.asyncio
async def test_speaking_messages_surround_each_clip() -> None:
    greeting = tone(0.4)
    reply = tone(0.4)
    behaviour = MockBehaviour(
        greeting=greeting,
        reply=reply,
        reply_delays_s=(0.2,),
        pace=2.0,
        messages=("bot-started-speaking", "bot-stopped-speaking"),
    )
    async with call(behaviour) as s:
        await s.wait_until(lambda: s.events.count("bot-stopped-speaking") == 1)
        await s.speak(0.2)
        await s.wait_until(lambda: s.events.count("bot-stopped-speaking") == 2)

        collapsed = [kind for kind, _ in itertools.groupby(s.events)]
        assert collapsed == [
            "bot-started-speaking",
            "audio",
            "bot-stopped-speaking",
            "bot-started-speaking",
            "audio",
            "bot-stopped-speaking",
        ]
        spoken = s.target.calls[0].spoken
        stopped = [t for t, kind in s.messages if kind == "bot-stopped-speaking"]
        assert len(spoken) == 2
        assert stopped[0] >= spoken[0].start + 0.4 - TOL
        assert stopped[1] >= spoken[1].start + 0.4 - TOL


@pytest.mark.asyncio
async def test_only_the_chosen_message_is_sent() -> None:
    clip = tone(0.2)
    behaviour = MockBehaviour(greeting=clip, messages=("bot-started-speaking",))
    async with call(behaviour) as s:
        await s.wait_bytes(len(clip))
        await asyncio.sleep(0.3)
        assert [kind for _, kind in s.messages] == ["bot-started-speaking"]


@pytest.mark.asyncio
async def test_stopped_message_follows_an_interruption() -> None:
    behaviour = MockBehaviour(
        greeting=tone(1.5),
        pace=2.0,
        stop_delay_s=0.2,
        messages=("bot-started-speaking", "bot-stopped-speaking"),
    )
    async with call(behaviour) as s:
        await s.wait_bytes(1)
        await asyncio.sleep(0.2)
        await s.speak(0.2)
        await s.wait_until(lambda: "bot-stopped-speaking" in s.events)
        assert s.events.index("interruption") < s.events.index("bot-stopped-speaking")
