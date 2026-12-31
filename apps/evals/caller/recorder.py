"""Call recorder: one monotonic clock for frames.jsonl and two WAV tracks."""

from __future__ import annotations

import io
import json
import wave
from typing import Any, Literal

from pipecat.frames.frames import (
    Frame,
    InputAudioRawFrame,
    InputTransportMessageFrame,
    InterruptionFrame,
    TextFrame,
    TranscriptionFrame,
)
from pipecat.serializers.protobuf import ProtobufFrameSerializer

from apps.evals.caller.client import FRAME_SAMPLES
from apps.evals.contracts import FrameLogLine

BOT_STARTED = "bot-started-speaking"
BOT_STOPPED = "bot-stopped-speaking"
_BOT_SPEAKING = (BOT_STARTED, BOT_STOPPED)


def _bot_speaking(frame: Frame) -> str | None:
    if not isinstance(frame, InputTransportMessageFrame) or not isinstance(
        frame.message, dict
    ):
        return None
    kind = frame.message.get("type")
    return kind if isinstance(kind, str) and kind in _BOT_SPEAKING else None


def _wav(pcm: bytes, rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(pcm)
    return buf.getvalue()


def _frame_type(frame: Frame) -> str:
    if isinstance(frame, InputTransportMessageFrame):
        return "message"
    return ProtobufFrameSerializer.DESERIALIZABLE_TYPES.get(
        type(frame), type(frame).__name__
    )


def _frame_text(frame: Frame) -> str | None:
    if isinstance(frame, (TextFrame, TranscriptionFrame)):
        text = frame.text
    elif isinstance(frame, InputTransportMessageFrame):
        text = json.dumps(frame.message, ensure_ascii=False)
    else:
        return None
    # Replace lone surrogates so one broken emoji cannot fail UTF-8 encoding on close.
    return text.encode("utf-8", errors="replace").decode("utf-8")


class Recorder:
    """Records one call: every frame in frames.jsonl, caller and bot audio as two WAV tracks (S1-R5, S1-R6).

    Audio is placed at its timestamp with silence filling gaps; audio less than
    512 samples late joins the preceding audio. Early caller audio trims the
    latest silence padding (never real audio) to recover alignment after a
    stall, while early bot audio queues after what is already buffered so
    nothing is dropped or overlapped. The bot track is what the caller heard,
    so audio still waiting to play when an InterruptionFrame arrives is removed
    (it stays in frames.jsonl). Both tracks are padded to the same length
    on close. Log lines are FrameLogLine JSON without null fields, seq from 1,
    t in seconds from start.
    """

    def __init__(self, *, rate: int, start: float) -> None:
        """Start recording at sample ``rate`` with ``start`` (time.monotonic()) as 0 s."""
        self._rate = rate
        self._start = start
        self._caller = bytearray()
        self._caller_pad_pos = 0
        self._caller_pad_len = 0
        self._bot = bytearray()
        self.cuts: list[int] = []  # byte positions where the agent was interrupted
        # latest started/stopped message from the agent and when it came, in call seconds
        self.bot_said: tuple[str, float] | None = None
        self._lines: list[str] = []

    @property
    def rate(self) -> int:
        """Sample rate of both audio tracks, in Hz."""
        return self._rate

    @property
    def bot_end(self) -> float:
        """Second at which the bot audio received so far finishes playing."""
        return len(self._bot) / (2 * self._rate)

    def seconds(self, t: float) -> float:
        """Convert a ``time.monotonic()`` timestamp to seconds from call start."""
        return t - self._start

    def bot_audio(self, start: int) -> bytes:
        """Return a copy of the bot PCM track from byte offset ``start``."""
        return bytes(self._bot[start:])

    def _reclaim_caller_pad(self, gap: int) -> None:
        # Reclaim stall padding on a catch-up burst so the caller track stays aligned.
        trim = min(-gap * 2, self._caller_pad_len)
        end = self._caller_pad_pos + self._caller_pad_len
        del self._caller[end - trim : end]
        self._caller_pad_len -= trim

    def _place(self, track: bytearray, pcm: bytes, t: float) -> None:
        if len(pcm) % 2:
            raise ValueError(f"PCM byte length must be even, got {len(pcm)}")
        offset = round((t - self._start) * self._rate)
        gap = offset - len(track) // 2
        # Sub-frame lateness is clock jitter; padding it would split continuous speech.
        if gap >= FRAME_SAMPLES:
            if track is self._caller:
                self._caller_pad_pos = len(track)
                self._caller_pad_len = gap * 2
            track.extend(b"\x00" * (gap * 2))
        elif track is self._caller and gap <= -FRAME_SAMPLES:
            self._reclaim_caller_pad(gap)
        track.extend(pcm)

    def _log(self, t: float, direction: Literal["sent", "recv"], **fields: Any) -> None:
        line = FrameLogLine(
            seq=len(self._lines) + 1,
            t=t - self._start,
            dir=direction,
            **fields,
        )
        self._lines.append(line.model_dump_json(exclude_none=True))

    def _received_audio(self, frame: InputAudioRawFrame, t: float) -> None:
        if frame.sample_rate != self._rate or frame.num_channels != 1:
            raise ValueError(
                f"expected {self._rate} Hz mono, got {frame.sample_rate} Hz {frame.num_channels} ch"
            )
        self._place(self._bot, frame.audio, t)
        self._log(
            t,
            "recv",
            type="audio",
            samples=len(frame.audio) // 2,
            rate=frame.sample_rate,
        )

    def sent(self, pcm: bytes, t: float, *, speech: bool) -> None:
        """Record a caller PCM frame sent at ``t`` (time.monotonic())."""
        self._place(self._caller, pcm, t)
        self._log(
            t,
            "sent",
            type="audio",
            samples=len(pcm) // 2,
            rate=self._rate,
            speech=speech,
        )

    def _cut_bot(self, t: float) -> None:
        pos = max(0, min(len(self._bot), round((t - self._start) * self._rate) * 2))
        del self._bot[pos:]
        self.cuts.append(pos)

    def received(self, frame: Frame, t: float) -> None:
        """Record a Pipecat frame received at ``t`` (time.monotonic())."""
        if isinstance(frame, InputAudioRawFrame):
            self._received_audio(frame, t)
            return
        if isinstance(frame, InterruptionFrame):
            self._cut_bot(t)
        elif (kind := _bot_speaking(frame)) is not None:
            self.bot_said = (kind, self.seconds(t))
        self._log(t, "recv", type=_frame_type(frame), text=_frame_text(frame))

    def close(self) -> dict[str, bytes]:
        """Return ``caller_track.wav``, ``bot_track.wav``, and ``frames.jsonl``."""
        length = max(len(self._caller), len(self._bot))
        caller = bytes(self._caller).ljust(length, b"\x00")
        bot = bytes(self._bot).ljust(length, b"\x00")
        return {
            "caller_track.wav": _wav(caller, self._rate),
            "bot_track.wav": _wav(bot, self._rate),
            "frames.jsonl": "".join(f"{line}\n" for line in self._lines).encode(
                "utf-8"
            ),
        }
