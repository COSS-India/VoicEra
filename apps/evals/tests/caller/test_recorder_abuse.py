"""Stress, boundary, and real-time tests for the call recorder."""

from __future__ import annotations

import asyncio
import io
import json
import random
import time
import wave
from collections.abc import Sequence

import pytest
from pipecat.frames.frames import (
    InputAudioRawFrame,
    InputTransportMessageFrame,
    TextFrame,
)

from apps.evals.calibration.mock_target import MockBehaviour, MockTarget, tone
from apps.evals.caller.client import FRAME_SAMPLES, CallConnection
from apps.evals.caller.recorder import Recorder
from apps.evals.contracts import FrameLogLine

RATE = 16000
PIECE_SAMPLES = 640
LOUD = b"\x10\x27" * FRAME_SAMPLES
SILENCE = bytes(FRAME_SAMPLES * 2)


def _wav_pcm(files: dict[str, bytes], name: str) -> bytes:
    with wave.open(io.BytesIO(files[name]), "rb") as wav:
        return wav.readframes(wav.getnframes())


def _parse_log(raw: bytes) -> list[FrameLogLine]:
    return [FrameLogLine.model_validate_json(line) for line in raw.split(b"\n") if line]


def _numbered(index: int, samples: int) -> bytes:
    return (index + 1).to_bytes(4, "little") * (samples // 2)


def _audio_frame(pcm: bytes) -> InputAudioRawFrame:
    return InputAudioRawFrame(pcm, RATE, 1)


def _track_positions(track: bytes, payloads: Sequence[bytes]) -> list[int]:
    positions: list[int] = []
    cursor = 0
    for payload in payloads:
        pos = track.index(payload, cursor)
        assert pos % 2 == 0
        positions.append(pos // 2)
        cursor = pos + len(payload)
    return positions


def _assert_aligned(
    track: bytes,
    payloads: Sequence[bytes],
    lines: Sequence[FrameLogLine],
    direction: str,
) -> None:
    side_lines = [line for line in lines if line.dir == direction]
    positions = _track_positions(track, payloads)
    assert len(positions) == len(side_lines)
    for pos, line in zip(positions, side_lines, strict=True):
        assert abs(pos - line.t * RATE) <= FRAME_SAMPLES


def _first_sound_sample(track: bytes, after_sample: int = 0) -> int:
    total = len(track) // 2
    for sample in range(max(0, after_sample), total):
        if track[sample * 2 : sample * 2 + 2] != b"\x00\x00":
            return sample
    raise AssertionError("no non-zero sample found")


def _last_sound_sample(track: bytes, start_sample: int, end_sample: int) -> int:
    for sample in range(min(end_sample, len(track) // 2) - 1, start_sample - 1, -1):
        if track[sample * 2 : sample * 2 + 2] != b"\x00\x00":
            return sample
    raise AssertionError("no non-zero sample found in range")


async def _send_frames(
    conn: CallConnection,
    rec: Recorder,
    frames: Sequence[bytes],
    *,
    speech: bool,
) -> list[float]:
    timestamps: list[float] = []
    for pcm in frames:
        t = await conn.send_frame(pcm)
        rec.sent(pcm, t, speech=speech)
        timestamps.append(t)
    return timestamps


@pytest.mark.parametrize("side", ["sent", "received"])
def test_half_a_sample_is_refused(side: str) -> None:
    rec = Recorder(rate=RATE, start=0.0)
    odd_pcm = b"\x01\x02" * 100 + b"\x09"
    with pytest.raises(ValueError):
        if side == "sent":
            rec.sent(odd_pcm, 0.0, speech=True)
        else:
            rec.received(_audio_frame(odd_pcm), 0.0)

    files = rec.close()
    assert _wav_pcm(files, "caller_track.wav") == b""
    assert _wav_pcm(files, "bot_track.wav") == b""
    assert files["frames.jsonl"] == b""


def test_broken_unicode_does_not_lose_the_call() -> None:
    rec = Recorder(rate=RATE, start=0.0)
    broken = json.loads('{"data": "cut \\ud83d"}')
    marathi = {"data": "नमस्ते कापूस"}
    rec.received(InputTransportMessageFrame(message=broken), 0.1)
    rec.received(InputTransportMessageFrame(message=marathi), 0.2)

    raw = rec.close()["frames.jsonl"]
    raw.decode("utf-8")
    lines = _parse_log(raw)
    assert len(lines) == 2
    assert lines[0].text is not None
    lines[0].text.encode("utf-8")
    assert "cut" in lines[0].text
    assert lines[1].text is not None
    assert json.loads(lines[1].text) == marathi


def test_unusual_text_stays_on_one_line() -> None:
    texts = ["a\nb", "x\u2028y", "\x00nul", "क्ष\u200dत्र", ""]
    rec = Recorder(rate=RATE, start=0.0)
    for i, text in enumerate(texts):
        rec.received(TextFrame(text), 0.1 * (i + 1))

    raw = rec.close()["frames.jsonl"]
    assert raw.endswith(b"\n")
    raw_lines = raw[:-1].split(b"\n")
    assert len(raw_lines) == len(texts)
    parsed = [FrameLogLine.model_validate_json(line) for line in raw_lines]
    assert [line.text for line in parsed] == texts


def test_three_minute_call_stays_aligned() -> None:
    rnd = random.Random(1)
    events: list[tuple[float, str, int]] = [
        (n * 0.032 + rnd.uniform(0.0, 0.010), "sent", n) for n in range(5625)
    ]
    events.extend((n * 0.040 + rnd.uniform(0.0, 0.010), "recv", n) for n in range(4500))
    events.sort()

    rec = Recorder(rate=RATE, start=0.0)
    t0 = time.monotonic()
    for t, direction, n in events:
        if direction == "sent":
            rec.sent(_numbered(n, FRAME_SAMPLES), t, speech=True)
        else:
            rec.received(_audio_frame(_numbered(n, PIECE_SAMPLES)), t)
    files = rec.close()
    elapsed = time.monotonic() - t0

    assert elapsed < 2.0
    caller_pcm = _wav_pcm(files, "caller_track.wav")
    bot_pcm = _wav_pcm(files, "bot_track.wav")
    assert len(caller_pcm) == len(bot_pcm)

    lines = _parse_log(files["frames.jsonl"])
    _assert_aligned(
        caller_pcm,
        [_numbered(n, FRAME_SAMPLES) for n in range(5625)],
        lines,
        "sent",
    )
    _assert_aligned(
        bot_pcm,
        [_numbered(n, PIECE_SAMPLES) for n in range(4500)],
        lines,
        "recv",
    )


def test_steady_early_audio_does_not_drift() -> None:
    times = [0.0, *(i * 0.040 for i in range(1500))]
    payloads = [_numbered(i, PIECE_SAMPLES) for i in range(len(times))]

    rec = Recorder(rate=RATE, start=0.0)
    for payload, t in zip(payloads, times, strict=True):
        rec.received(_audio_frame(payload), t)

    files = rec.close()
    positions = _track_positions(_wav_pcm(files, "bot_track.wav"), payloads)
    lines = _parse_log(files["frames.jsonl"])
    assert len(positions) == len(lines)
    for pos, line in zip(positions, lines, strict=True):
        assert pos - round(line.t * RATE) <= PIECE_SAMPLES


def test_network_stall_loses_nothing_and_recovers() -> None:
    times = [1.0 if 0.6 < n * 0.040 < 1.0 else n * 0.040 for n in range(50)]
    times.append(times[-1] + 1.0)
    payloads = [_numbered(i, PIECE_SAMPLES) for i in range(len(times))]

    rec = Recorder(rate=RATE, start=0.0)
    for payload, t in zip(payloads, times, strict=True):
        rec.received(_audio_frame(payload), t)

    files = rec.close()
    positions = _track_positions(_wav_pcm(files, "bot_track.wav"), payloads)
    lines = _parse_log(files["frames.jsonl"])
    assert abs(positions[-1] - lines[-1].t * RATE) <= FRAME_SAMPLES


def test_close_twice_gives_the_same_files() -> None:
    rec = Recorder(rate=RATE, start=0.0)
    rec.sent(_numbered(0, FRAME_SAMPLES), 0.1, speech=True)
    rec.received(_audio_frame(_numbered(1, PIECE_SAMPLES)), 0.5)
    rec.received(TextFrame("hello"), 0.6)

    assert rec.close() == rec.close()


@pytest.mark.asyncio
async def test_recording_a_real_conversation() -> None:
    greeting = tone(0.8, rate=RATE)
    reply = tone(0.5, rate=RATE)
    behaviour = MockBehaviour(
        greeting=greeting,
        reply=reply,
        reply_delays_s=(0.4,),
        stop_delay_s=0.2,
    )

    async with MockTarget(behaviour=behaviour) as target:
        start = time.monotonic()
        rec = Recorder(rate=RATE, start=start)
        async with CallConnection(
            target.url(), rate=RATE, on_frame=rec.received
        ) as conn:
            await _send_frames(conn, rec, [SILENCE] * 5, speech=False)
            await _send_frames(conn, rec, [LOUD] * 8, speech=True)
            await _send_frames(conn, rec, [SILENCE] * 40, speech=False)
        files = rec.close()
        call = target.calls[0]

    bot_pcm = _wav_pcm(files, "bot_track.wav")
    caller_pcm = _wav_pcm(files, "caller_track.wav")
    assert len(bot_pcm) == len(caller_pcm)
    assert [sp.kind for sp in call.spoken] == ["greeting", "reply"]

    spoken_starts: list[int] = []
    for sp in call.spoken:
        search_from = int(max(0.0, sp.start - start - 0.1) * RATE)
        first_sound = _first_sound_sample(bot_pcm, search_from)
        assert abs(first_sound - (sp.start - start) * RATE) <= FRAME_SAMPLES
        spoken_starts.append(first_sound)

    reply_search_from = int(max(0.0, call.spoken[1].start - start - 0.1) * RATE)
    greeting_end = _last_sound_sample(bot_pcm, spoken_starts[0], reply_search_from)
    assert greeting_end - spoken_starts[0] + 1 < len(greeting) // 2

    first_loud_sample = _first_sound_sample(caller_pcm)
    first_loud_arrival = next(a.t for a in call.audio if a.pcm == LOUD)
    assert abs(first_loud_sample - (first_loud_arrival - start) * RATE) <= FRAME_SAMPLES


@pytest.mark.asyncio
async def test_fifty_recorded_calls_at_once() -> None:
    greeting = tone(1.5, rate=RATE)
    frames = [_numbered(i, FRAME_SAMPLES) for i in range(60)]
    expected_span = (len(frames) - 1) * 0.032

    async def run_one(target: MockTarget, idx: int) -> None:
        rec = Recorder(rate=RATE, start=time.monotonic())
        async with CallConnection(
            target.url(f"/{idx}"), rate=RATE, on_frame=rec.received
        ) as conn:
            ts = await _send_frames(conn, rec, frames, speech=True)
            await asyncio.sleep(0.15)
        files = rec.close()

        assert abs((ts[-1] - ts[0]) - expected_span) / expected_span < 0.05
        _track_positions(_wav_pcm(files, "caller_track.wav"), frames)

        lines = _parse_log(files["frames.jsonl"])
        sent_audio = [
            line for line in lines if line.dir == "sent" and line.type == "audio"
        ]
        recv_samples = sum(
            line.samples or 0
            for line in lines
            if line.dir == "recv" and line.type == "audio"
        )
        assert len(sent_audio) == len(frames)
        assert recv_samples == len(greeting) // 2

    async with MockTarget(behaviour=MockBehaviour(greeting=greeting)) as target:
        await asyncio.gather(*(run_one(target, i) for i in range(50)))
