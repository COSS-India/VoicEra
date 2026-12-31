"""Tests for the call recorder."""

from __future__ import annotations

import asyncio
import io
import json
import time
import wave

import pytest
from pipecat.frames.frames import (
    InputAudioRawFrame,
    InputTransportMessageFrame,
    InterruptionFrame,
    OutputAudioRawFrame,
    TextFrame,
    TranscriptionFrame,
)

from apps.evals.calibration.mock_target import MockTarget
from apps.evals.caller.client import FRAME_SAMPLES, CallConnection
from apps.evals.caller.recorder import Recorder
from apps.evals.contracts import FrameLogLine

RATE = 16000
START = 100.0


def _pcm(tag: int, samples: int = FRAME_SAMPLES) -> bytes:
    """Recognisable non-zero PCM16 mono payload unique to ``tag``."""
    return bytes((tag, 0xA5)) * samples


def _read_wav(data: bytes) -> tuple[int, int, int, bytes]:
    with wave.open(io.BytesIO(data), "rb") as wav:
        return (
            wav.getnchannels(),
            wav.getsampwidth(),
            wav.getframerate(),
            wav.readframes(wav.getnframes()),
        )


def _parse_log(data: bytes) -> list[FrameLogLine]:
    return [
        FrameLogLine.model_validate_json(line)
        for line in data.splitlines()
        if line.strip()
    ]


def _assert_audio_aligned(
    track: bytes, pairs: list[tuple[FrameLogLine, bytes]]
) -> None:
    for line, pcm in pairs:
        pos_bytes = track.index(pcm)
        assert pos_bytes % 2 == 0
        assert abs(pos_bytes // 2 - line.t * RATE) < FRAME_SAMPLES


def test_log_has_every_frame_in_order() -> None:
    rec = Recorder(rate=RATE, start=START)
    rec.sent(_pcm(1), START + 0.5, speech=True)
    rec.received(InputAudioRawFrame(_pcm(2, 640), RATE, 1), START + 0.6)
    rec.sent(_pcm(3), START + 0.7, speech=False)

    files = rec.close()
    raw = files["frames.jsonl"]
    assert b"null" not in raw

    lines = _parse_log(raw)
    assert [line.seq for line in lines] == [1, 2, 3]
    assert [line.dir for line in lines] == ["sent", "recv", "sent"]
    assert [line.type for line in lines] == ["audio", "audio", "audio"]
    assert [line.samples for line in lines] == [512, 640, 512]
    assert [line.rate for line in lines] == [RATE, RATE, RATE]
    assert [line.t for line in lines] == pytest.approx([0.5, 0.6, 0.7])
    assert [line.speech for line in lines] == [True, None, False]


def test_text_frames_are_logged() -> None:
    rec = Recorder(rate=RATE, start=START)
    msg = {"type": "bot-output", "data": "कीड"}
    rec.received(TextFrame("नमस्ते"), START + 0.1)
    rec.received(TranscriptionFrame("कापूस", "u", "ts"), START + 0.2)
    rec.received(InputTransportMessageFrame(message=msg), START + 0.3)
    rec.received(InterruptionFrame(), START + 0.4)

    files = rec.close()
    lines = _parse_log(files["frames.jsonl"])
    assert [line.seq for line in lines] == [1, 2, 3, 4]
    assert [line.type for line in lines] == [
        "text",
        "transcription",
        "message",
        "interruption",
    ]
    assert lines[0].text == "नमस्ते"
    assert lines[1].text == "कापूस"
    assert lines[2].text is not None
    assert "कीड" in lines[2].text
    assert json.loads(lines[2].text) == msg
    assert lines[3].text is None

    _, _, _, bot_pcm = _read_wav(files["bot_track.wav"])
    assert bot_pcm == b""


@pytest.mark.parametrize("side", ["caller", "bot"])
def test_silence_fills_a_gap(side: str) -> None:
    rec = Recorder(rate=RATE, start=START)
    first, second = _pcm(1), _pcm(2)
    if side == "caller":
        rec.sent(first, START, speech=True)
        rec.sent(second, START + 1.0, speech=True)
        track_name = "caller_track.wav"
    else:
        rec.received(InputAudioRawFrame(first, RATE, 1), START)
        rec.received(InputAudioRawFrame(second, RATE, 1), START + 1.0)
        track_name = "bot_track.wav"

    _, _, _, pcm = _read_wav(rec.close()[track_name])
    second_offset = RATE * 2
    assert pcm[: len(first)] == first
    assert pcm[len(first) : second_offset] == b"\x00" * (second_offset - len(first))
    assert pcm[second_offset : second_offset + len(second)] == second


@pytest.mark.parametrize("side", ["caller", "bot"])
@pytest.mark.parametrize(("gap", "silence_samples"), [(511, 0), (512, 512)])
def test_gap_limit(side: str, gap: int, silence_samples: int) -> None:
    rec = Recorder(rate=RATE, start=0.0)
    first, second = _pcm(1), _pcm(2)
    t_second = (FRAME_SAMPLES + gap) / RATE
    if side == "caller":
        rec.sent(first, 0.0, speech=True)
        rec.sent(second, t_second, speech=True)
        track_name = "caller_track.wav"
    else:
        rec.received(InputAudioRawFrame(first, RATE, 1), 0.0)
        rec.received(InputAudioRawFrame(second, RATE, 1), t_second)
        track_name = "bot_track.wav"

    _, _, _, pcm = _read_wav(rec.close()[track_name])
    assert pcm == first + b"\x00" * (silence_samples * 2) + second


def test_jitter_does_not_cut_speech() -> None:
    rec = Recorder(rate=RATE, start=START)
    jitter = [0.0, 0.002, 0.009, 0.001, 0.010, 0.004, 0.007, 0.003, 0.008, 0.005]
    frames = [_pcm(i + 1) for i in range(len(jitter))]
    for i, late in enumerate(jitter):
        rec.sent(frames[i], START + i * 0.032 + late, speech=True)

    _, _, _, pcm = _read_wav(rec.close()["caller_track.wav"])
    assert pcm == b"".join(frames)


def test_early_bot_audio_is_queued() -> None:
    rec = Recorder(rate=RATE, start=START)
    frames = [_pcm(i + 1, 640) for i in range(5)]
    for frame in frames:
        rec.received(InputAudioRawFrame(frame, RATE, 1), START + 1.0)

    _, _, _, pcm = _read_wav(rec.close()["bot_track.wav"])
    assert pcm == b"\x00" * (RATE * 2) + b"".join(frames)


def test_tracks_have_the_same_length_and_format() -> None:
    rec = Recorder(rate=RATE, start=START)
    rec.sent(_pcm(1), START, speech=True)
    rec.received(InputAudioRawFrame(_pcm(2), RATE, 1), START + 2.0)

    files = rec.close()
    caller_ch, caller_w, caller_r, caller_pcm = _read_wav(files["caller_track.wav"])
    bot_ch, bot_w, bot_r, bot_pcm = _read_wav(files["bot_track.wav"])
    assert (caller_ch, caller_w, caller_r) == (1, 2, RATE)
    assert (bot_ch, bot_w, bot_r) == (1, 2, RATE)
    assert len(caller_pcm) == len(bot_pcm) > 0


def test_empty_call_gives_empty_files() -> None:
    files = Recorder(rate=RATE, start=START).close()
    assert set(files) == {"caller_track.wav", "bot_track.wav", "frames.jsonl"}
    assert _read_wav(files["caller_track.wav"]) == (1, 2, RATE, b"")
    assert _read_wav(files["bot_track.wav"]) == (1, 2, RATE, b"")
    assert files["frames.jsonl"] == b""


@pytest.mark.parametrize(("rate", "channels"), [(8000, 1), (RATE, 2)])
def test_wrong_audio_format_is_refused(rate: int, channels: int) -> None:
    rec = Recorder(rate=RATE, start=START)
    with pytest.raises(ValueError):
        rec.received(InputAudioRawFrame(_pcm(1), rate, channels), START)


@pytest.mark.asyncio
async def test_log_times_match_track_positions() -> None:
    start = time.monotonic()
    recorder = Recorder(rate=RATE, start=start)
    bot_pcm_frame = _pcm(99, 640)
    sent_frames = [_pcm(i + 1) for i in range(10)]

    async with (
        MockTarget(on_connect=[OutputAudioRawFrame(bot_pcm_frame, RATE, 1)]) as target,
        CallConnection(target.url(), rate=RATE, on_frame=recorder.received) as conn,
    ):
        for frame in sent_frames[:5]:
            t = await conn.send_frame(frame)
            recorder.sent(frame, t, speech=True)
        await asyncio.sleep(0.3)
        for frame in sent_frames[5:]:
            t = await conn.send_frame(frame)
            recorder.sent(frame, t, speech=True)

    files = recorder.close()
    _, _, _, caller_pcm = _read_wav(files["caller_track.wav"])
    _, _, _, bot_pcm = _read_wav(files["bot_track.wav"])
    audio_lines = [
        line for line in _parse_log(files["frames.jsonl"]) if line.type == "audio"
    ]
    sent_lines = [line for line in audio_lines if line.dir == "sent"]
    recv_lines = [line for line in audio_lines if line.dir == "recv"]

    assert len(sent_lines) == 10
    assert len(recv_lines) == 1
    _assert_audio_aligned(caller_pcm, list(zip(sent_lines, sent_frames, strict=True)))
    _assert_audio_aligned(bot_pcm, [(recv_lines[0], bot_pcm_frame)])


def test_caller_recovers_alignment_after_short_stall() -> None:
    rec = Recorder(rate=RATE, start=START)
    step = FRAME_SAMPLES / RATE
    late = START + 20 * step + 0.15
    times = [
        START + i * step if i < 20 else max(START + i * step, late) for i in range(81)
    ]
    silence = b"\x00" * (FRAME_SAMPLES * 2)
    marker = _pcm(1)

    for i, t in enumerate(times):
        rec.sent(marker if i == 70 else silence, t, speech=i == 70)

    _, _, _, pcm = _read_wav(rec.close()["caller_track.wav"])
    pos_bytes = pcm.index(marker)
    assert pos_bytes % 2 == 0
    assert abs(pos_bytes // 2 - round((times[70] - START) * RATE)) < FRAME_SAMPLES


def test_caller_short_stall_keeps_all_frames_in_order() -> None:
    rec = Recorder(rate=RATE, start=START)
    step = FRAME_SAMPLES / RATE
    late = START + 20 * step + 0.15
    times = [
        START + i * step if i < 20 else max(START + i * step, late) for i in range(81)
    ]
    frames = [_pcm(i + 1) for i in range(81)]

    for frame, t in zip(frames, times, strict=True):
        rec.sent(frame, t, speech=True)

    _, _, _, pcm = _read_wav(rec.close()["caller_track.wav"])
    cursor = 0
    positions: list[int] = []
    for frame in frames:
        pos = pcm.index(frame, cursor)
        assert pos % 2 == 0
        positions.append(pos // 2)
        cursor = pos + len(frame)
    assert abs(positions[70] - round((times[70] - START) * RATE)) < FRAME_SAMPLES


def test_caller_real_pause_keeps_gap() -> None:
    rec = Recorder(rate=RATE, start=START)
    step = FRAME_SAMPLES / RATE
    for i in range(10):
        rec.sent(_pcm(i + 1), START + i * step, speech=True)

    resume = START + 10 * step + 1.0
    first_after = _pcm(11)
    for j in range(10):
        frame = first_after if j == 0 else _pcm(11 + j)
        rec.sent(frame, resume + j * step, speech=True)

    _, _, _, pcm = _read_wav(rec.close()["caller_track.wav"])
    pos_bytes = pcm.index(first_after)
    assert pos_bytes % 2 == 0
    assert abs(pos_bytes // 2 - round((resume - START) * RATE)) < FRAME_SAMPLES


def test_bot_burst_audio_still_queues_after_first_frame() -> None:
    rec = Recorder(rate=RATE, start=START)
    frames = [_pcm(i + 1) for i in range(11)]
    for frame in frames:
        rec.received(InputAudioRawFrame(frame, RATE, 1), START + 1.0)

    _, _, _, pcm = _read_wav(rec.close()["bot_track.wav"])
    assert pcm == b"\x00" * (RATE * 2) + b"".join(frames)


def test_rate_and_seconds() -> None:
    rec = Recorder(rate=8000, start=START)
    assert rec.rate == 8000
    assert rec.seconds(START) == pytest.approx(0.0)
    assert rec.seconds(START + 1.25) == pytest.approx(1.25)


def test_bot_audio_reads_offsets_padding_and_excludes_caller() -> None:
    rec = Recorder(rate=RATE, start=START)
    caller_frame, first, second = _pcm(9), _pcm(1), _pcm(2)

    assert rec.bot_audio(0) == b""
    rec.sent(caller_frame, START, speech=True)
    assert rec.bot_audio(0) == b""

    rec.received(InputAudioRawFrame(first, RATE, 1), START)
    assert rec.bot_audio(0) == first
    offset = len(first)
    assert rec.bot_audio(offset) == b""

    rec.received(InputAudioRawFrame(second, RATE, 1), START + 1.0)
    pad = b"\x00" * (RATE * 2 - len(first))
    assert rec.bot_audio(0) == first + pad + second
    assert rec.bot_audio(offset) == pad + second
    assert caller_frame not in rec.bot_audio(0)


def test_interruption_truncates_bot_track_and_keeps_full_log() -> None:
    rec = Recorder(rate=RATE, start=START)
    first_half = _pcm(1, RATE // 2)
    second_half = _pcm(2, RATE // 2)
    rec.received(InputAudioRawFrame(first_half, RATE, 1), START)
    rec.received(InputAudioRawFrame(second_half, RATE, 1), START)
    rec.received(InterruptionFrame(), START + 0.5)

    assert rec.bot_audio(0) == first_half
    assert rec.cuts == [16000]

    files = rec.close()
    lines = _parse_log(files["frames.jsonl"])
    assert [line.type for line in lines] == ["audio", "audio", "interruption"]
    assert [line.samples for line in lines] == [RATE // 2, RATE // 2, None]


def test_interruption_after_audio_finished_leaves_track_unchanged() -> None:
    rec = Recorder(rate=RATE, start=START)
    audio = _pcm(1, RATE)
    rec.received(InputAudioRawFrame(audio, RATE, 1), START)
    rec.received(InterruptionFrame(), START + 2.0)

    assert rec.bot_audio(0) == audio
    assert rec.cuts == [32000]


def test_reply_after_interruption_is_placed_with_silence_gap() -> None:
    rec = Recorder(rate=RATE, start=START)
    first_half = _pcm(1, RATE // 2)
    second_half = _pcm(2, RATE // 2)
    reply = _pcm(3, 640)
    rec.received(InputAudioRawFrame(first_half, RATE, 1), START)
    rec.received(InputAudioRawFrame(second_half, RATE, 1), START)
    rec.received(InterruptionFrame(), START + 0.5)
    rec.received(InputAudioRawFrame(reply, RATE, 1), START + 0.7)

    gap = b"\x00" * (round(0.2 * RATE) * 2)
    assert rec.bot_audio(0) == first_half + gap + reply
    assert rec.cuts == [16000]


def test_interruption_before_any_audio() -> None:
    rec = Recorder(rate=RATE, start=START)
    rec.received(InterruptionFrame(), START + 0.3)

    assert rec.cuts == [0]
    assert rec.bot_audio(0) == b""


def test_interruption_does_not_change_caller_track() -> None:
    rec = Recorder(rate=RATE, start=START)
    caller_pcm = _pcm(7, RATE)
    rec.sent(caller_pcm, START, speech=True)
    rec.received(InputAudioRawFrame(_pcm(1, RATE), RATE, 1), START)
    rec.received(InterruptionFrame(), START + 0.5)

    _, _, _, track = _read_wav(rec.close()["caller_track.wav"])
    assert track == caller_pcm


def test_two_interruptions_record_both_cuts_in_order() -> None:
    rec = Recorder(rate=RATE, start=START)
    first = _pcm(1, RATE)
    second = _pcm(2, RATE)
    rec.received(InputAudioRawFrame(first, RATE, 1), START)
    rec.received(InterruptionFrame(), START + 0.5)
    rec.received(InputAudioRawFrame(second, RATE, 1), START + 0.7)
    rec.received(InterruptionFrame(), START + 1.0)

    gap = b"\x00" * (round(0.2 * RATE) * 2)
    assert rec.cuts == [16000, 32000]
    assert rec.bot_audio(0) == first[:16000] + gap + second[: round(0.3 * RATE) * 2]


def test_bot_said_keeps_the_latest_speaking_message() -> None:
    rec = Recorder(rate=RATE, start=START)
    assert rec.bot_said is None

    rec.received(
        InputTransportMessageFrame(
            message={"label": "rtvi-ai", "type": "bot-started-speaking"}
        ),
        START + 1.0,
    )
    assert rec.bot_said is not None
    assert rec.bot_said[0] == "bot-started-speaking"
    assert rec.bot_said[1] == pytest.approx(1.0)

    rec.received(
        InputTransportMessageFrame(
            message={"label": "rtvi-ai", "type": "bot-stopped-speaking"}
        ),
        START + 2.0,
    )
    assert rec.bot_said is not None
    assert rec.bot_said[0] == "bot-stopped-speaking"
    assert rec.bot_said[1] == pytest.approx(2.0)

    others: list[object] = [
        {"type": "bot-output"},
        ["bot-started-speaking"],
        "bot-started-speaking",
        None,
        {"type": ["bot-started-speaking"]},
        {"type": {}},
    ]
    for idx, payload in enumerate(others, start=1):
        rec.received(
            InputTransportMessageFrame(message=payload), START + 2.0 + idx * 0.1
        )
        assert rec.bot_said is not None
        assert rec.bot_said[0] == "bot-stopped-speaking"
        assert rec.bot_said[1] == pytest.approx(2.0)

    lines = _parse_log(rec.close()["frames.jsonl"])
    assert len(lines) == 2 + len(others)
    assert [line.seq for line in lines] == list(range(1, len(lines) + 1))


def test_bot_end_is_when_received_audio_finishes_playing() -> None:
    rec = Recorder(rate=RATE, start=START)
    assert rec.bot_end == 0.0

    rec.received(InputAudioRawFrame(_pcm(1, RATE), RATE, 1), START + 0.5)
    assert rec.bot_end == pytest.approx(1.5)

    rec.received(InterruptionFrame(), START + 1.0)
    assert rec.bot_end == pytest.approx(1.0)
