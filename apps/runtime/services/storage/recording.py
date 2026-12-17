"""System call recording with PII muting, uploaded to object storage at call end.

Objects are stored at ``voicera-calls/{org_id}/{call_id}/recording.wav``.

``TimedAudioBufferProcessor`` is Pipecat's stock recorder plus a note of when each
agent sentence was played. ``CallRecording`` holds the caller and agent tracks in
memory when the call ends, mutes what the transcript redaction found once the
transcript is ready, mixes them and uploads only the muted version. The
unmuted audio never leaves this process's memory.
"""

from __future__ import annotations

import asyncio
import io
import time
import wave
from collections.abc import Sequence
from typing import Any

from loguru import logger
from pipecat.audio.utils import mix_audio
from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    Frame,
    InputAudioRawFrame,
    OutputAudioRawFrame,
    TTSTextFrame,
    UserStartedSpeakingFrame,
)
from pipecat.processors.audio.audio_buffer_processor import AudioBufferProcessor
from pipecat.processors.frame_processor import FrameDirection

from apps.runtime.services.privacy.audio import (
    AgentSegment,
    TurnTiming,
    mute,
    plan_mutes,
)
from apps.runtime.services.storage.call_artifacts import save_and_link

# How long call end waits for the recorder to hand over its tracks.
_TRACKS_TIMEOUT_SECS = 10.0


def _wav(audio: bytes, sample_rate: int) -> bytes:
    """16-bit mono WAV. Written here rather than imported from
    ``services.pipecat.audio``: importing that package pulls in the pipeline,
    which imports this module, so the import would only work in one order."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(audio)
    return buffer.getvalue()


class TimedAudioBufferProcessor(AudioBufferProcessor):
    """Stock ``AudioBufferProcessor`` that also records when agent text was spoken.

    It sits right after ``transport.output()``. TTS services send their text in
    one of two ways, and the output transport releases it differently:

    - **Sentence text** (no presentation timestamp; Bhashini, the model-server
      TTS services): the ``TTSTextFrame`` is queued behind the sentence's audio,
      so it arrives just after that audio was played. A sentence runs from the
      previous text, or from the moment the agent started speaking, to its own.
    - **Word text** (``frame.pts`` set; word-timestamp services such as Cartesia
      and ElevenLabs): one ``TTSTextFrame`` per word, released when that word
      starts playing. A word runs from its own frame to the next word's frame,
      or to the moment the agent stopped speaking.

    Times are in seconds from the start of the recording, the same wall clock the
    recorder aligns its tracks to.

    The recorder's tracks begin with the first audio it receives, not when
    recording is switched on, so the clock starts at the first audio (or
    speaking) frame.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.recording_started_at: float | None = None
        self.agent_segments: list[AgentSegment] = []
        self._segment_start: float | None = None
        self._open_word: tuple[float, str] | None = None
        self._awaiting_first_audio = False

    async def start_recording(self) -> None:
        await super().start_recording()
        self.recording_started_at = None
        self.agent_segments = []
        self._segment_start = None
        self._open_word = None
        self._awaiting_first_audio = True

    def _offset(self) -> float:
        return time.time() - (self.recording_started_at or time.time())

    def _close_word(self, now: float) -> bool:
        """End the word that is playing, if any. True if there was one."""
        if self._open_word is None:
            return False
        start, text = self._open_word
        self.agent_segments.append(AgentSegment(start, max(start, now), text))
        self._open_word = None
        return True

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        if self._awaiting_first_audio and isinstance(
            frame,
            (InputAudioRawFrame, OutputAudioRawFrame, BotStartedSpeakingFrame, UserStartedSpeakingFrame),
        ):
            self.recording_started_at = time.time()
            self._awaiting_first_audio = False
        if self.recording_started_at is not None and direction == FrameDirection.DOWNSTREAM:
            if isinstance(frame, BotStartedSpeakingFrame):
                now = self._offset()
                self._close_word(now)
                self._segment_start = now
            elif isinstance(frame, TTSTextFrame) and frame.text and frame.text.strip():
                now = self._offset()
                if frame.pts:
                    # Word text, released as the word starts: it runs until the next one.
                    self._close_word(now)
                    self._open_word = (now, frame.text)
                    self._segment_start = None
                else:
                    # Sentence text, released after its audio: it ran until now.
                    self._close_word(now)
                    start = self._segment_start if self._segment_start is not None else now
                    self.agent_segments.append(AgentSegment(start, now, frame.text))
                    self._segment_start = now
            elif isinstance(frame, BotStoppedSpeakingFrame):
                now = self._offset()
                # Audio after the last sentence's text: cut off by an interruption.
                if (
                    not self._close_word(now)
                    and self._segment_start is not None
                    and now - self._segment_start > 0.25
                ):
                    self.agent_segments.append(AgentSegment(self._segment_start, now, None))
                self._segment_start = None
        await super().process_frame(frame, direction)


class CallRecording:
    """Holds one call's tracks until the transcript is redacted, then uploads."""

    def __init__(self, *, org_id: str, call_id: str, recorder: TimedAudioBufferProcessor) -> None:
        self._org_id = org_id
        self._call_id = call_id
        self._recorder = recorder
        self._tracks: tuple[bytes, bytes, int] | None = None
        self._ready = asyncio.Event()
        self._flushed = False

    def hold(self, user: bytes, bot: bytes, sample_rate: int) -> None:
        self._tracks = (user, bot, sample_rate)
        self._ready.set()

    def render(self, turns: Sequence[TurnTiming]) -> bytes | None:
        """The recording as it is stored: PII muted, caller and agent mixed to mono."""
        if self._tracks is None:
            return None
        user, bot, sample_rate = self._tracks
        started_at = self._recorder.recording_started_at or 0.0
        user_windows, agent_windows = plan_mutes(turns, self._recorder.agent_segments, started_at)
        if user_windows or agent_windows:
            logger.info(
                "Muting PII in recording call_id={} caller_parts={} agent_parts={}",
                self._call_id,
                len(user_windows),
                len(agent_windows),
            )
        user = mute(user, sample_rate, user_windows)
        bot = mute(bot, sample_rate, agent_windows)
        return _wav(mix_audio(user, bot), sample_rate)

    async def flush(self, turns: Sequence[TurnTiming] | None) -> None:
        """Mute, mix and upload the recording (once per call).

        ``turns`` is ``None`` when the transcript was never redacted (its step
        failed): what to mute is unknown, so the recording is not stored.
        """
        if self._flushed:
            return
        self._flushed = True
        if turns is None:
            self._tracks = None
            logger.error(
                "Transcript redaction did not run, so PII in the recording cannot be muted; "
                "not storing the recording call_id={}",
                self._call_id,
            )
            return
        try:
            await asyncio.wait_for(self._ready.wait(), timeout=_TRACKS_TIMEOUT_SECS)
        except TimeoutError:
            logger.warning("No recording audio arrived call_id={}", self._call_id)
            return
        try:
            data = self.render(turns)
        except Exception:  # noqa: BLE001
            # Never store the recording unmuted because muting failed.
            logger.exception("Recording PII muting failed; not storing call_id={}", self._call_id)
            return
        finally:
            self._tracks = None
        if data is None:
            return
        await save_and_link(
            org_id=self._org_id,
            call_id=self._call_id,
            filename="recording.wav",
            data=data,
            content_type="audio/wav",
            url_field="recording_url",
        )
