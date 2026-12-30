"""Detects when the agent speaks on the recorder's bot track."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from pipecat.audio.vad.silero import SileroVADAnalyzer

from apps.evals.caller.recorder import BOT_STARTED, BOT_STOPPED, Recorder
from apps.evals.caller.turn_model import TurnModel
from apps.evals.common.config import CallerSettings

# Received audio is noticed at most this late.
_DETECTION_DELAY_S = 0.15
# Lead-in as Pipecat gives the model, and the most audio it hears.
_MODEL_LEAD_S = 0.5
_MODEL_AUDIO_S = 8.0


@dataclass
class Utterance:
    """One agent utterance in play time, in recorder seconds."""

    start: float
    end: float
    cut: bool = False  # interrupted, so never a full answer


def load_vad(rate: int) -> SileroVADAnalyzer:
    """Load and configure Silero VAD for ``rate`` Hz."""
    vad = SileroVADAnalyzer(sample_rate=rate)
    vad.set_sample_rate(rate)
    return vad


def is_speech(vad: SileroVADAnalyzer, window: bytes, confidence: float) -> bool:
    """Return whether ``window`` has speech at or above ``confidence``."""
    # The bot track is padded with digital silence while the agent says nothing;
    # feeding it all through Silero when the agent speaks again stalls parallel
    # calls and dulls Silero, causing one-word replies to be missed.
    if not any(window):
        return False
    raw = vad.voice_confidence(window)
    # Pipecat returns plain 0 (not a numpy value) after swallowing an exception;
    # raise so the call is marked as our fault rather than the agent's silence.
    if not hasattr(raw, "item"):
        raise RuntimeError("speech detector failed")
    return float(raw.item()) >= confidence


class BotSpeech:
    """Tracks agent speech in play time from the recorder's bot track.

    Burst audio counts until it would finish playing. Recorder cuts from
    interruptions trim buffered speech and force later audio to start a new
    utterance.
    """

    def __init__(
        self,
        recorder: Recorder,
        settings: CallerSettings,
        vad: SileroVADAnalyzer | None = None,
        turn_model: TurnModel | None = None,
    ) -> None:
        """Start watching ``recorder``'s bot track using ``settings``.

        Raises ``ValueError`` (via ``SileroVADAnalyzer.set_sample_rate``) if
        ``recorder.rate`` is not 8000 or 16000 Hz.
        """
        self._recorder = recorder
        self._settings = settings
        # Do not use analyze_audio or its state machine: it only moves when audio
        # arrives, and an agent may simply stop sending.
        self._vad = vad if vad is not None else load_vad(recorder.rate)
        self._turn_model = turn_model
        self._check: asyncio.Task[bool] | None = None
        self._checked_end: float | None = None
        self._window = self._vad.num_frames_required()
        self._read = 0
        self._cuts_seen = 0
        # Set by an interruption; the next speech is a new utterance.
        self._split = False
        self._run_start: float | None = None
        self._spoke_at = 0.0  # when our latest line started
        self.utterances: list[Utterance] = []
        """Detected agent utterances in play time."""

    def _new_since_our_line(self) -> bool:
        """Return whether the agent says it started again after the speech we talked over."""
        kind, at = self._recorder.bot_said or ("", 0.0)
        last = self.utterances[-1]
        return (
            self._settings.follow_bot_messages
            and kind == BOT_STARTED
            and last.start < self._spoke_at
            # Speech is measured in whole detector windows.
            and last.end <= at + self._window / self._recorder.rate
        )

    def _continues(self, start: float) -> bool:
        return (
            not self._split
            and bool(self.utterances)
            and start - self.utterances[-1].end < self._settings.bot_stop_gap_s
            and not self._new_since_our_line()
        )

    def _heard(self, start: float, end: float) -> None:
        if self._continues(start):
            self.utterances[-1].end = end
            self._run_start = None
            return
        if self._run_start is None:
            self._run_start = start
        if end - self._run_start >= self._settings.bot_min_speech_s:
            self.utterances.append(Utterance(start=self._run_start, end=end))
            self._run_start = None
            self._split = False

    def _step(self, window: bytes, byte_pos: int) -> None:
        if not is_speech(self._vad, window, self._settings.bot_speech_confidence):
            self._run_start = None
            return
        offset = byte_pos // 2
        rate = self._recorder.rate
        self._heard(offset / rate, (offset + self._window) / rate)

    def _read_to(self, limit: int | None = None) -> None:
        if limit is not None and limit <= self._read:
            return
        pcm = self._recorder.bot_audio(self._read)
        if limit is not None:
            pcm = pcm[: limit - self._read]
        window_bytes = self._window * 2
        whole = len(pcm) - len(pcm) % window_bytes
        for pos in range(0, whole, window_bytes):
            self._step(pcm[pos : pos + window_bytes], self._read + pos)
        self._read += whole

    def _cut(self, byte_pos: int) -> None:
        cut_s = byte_pos / (2 * self._recorder.rate)
        while self.utterances and self.utterances[-1].start >= cut_s:
            self.utterances.pop()
        if self.utterances and self.utterances[-1].end > cut_s:
            self.utterances[-1].end = cut_s
        if self.utterances:
            self.utterances[-1].cut = True
        self._read = byte_pos
        self._run_start = None
        self._split = True

    def update(self) -> None:
        """Advance detection over any new complete windows in the bot track."""
        cuts = self._recorder.cuts[self._cuts_seen :]
        self._cuts_seen += len(cuts)
        for cut in cuts:
            self._read_to(cut)
            self._cut(cut)
        self._read_to()

    def we_spoke(self, t: float) -> None:
        """Note that our line started at ``t``; if the agent was quiet, its next speech is new."""
        self._spoke_at = t
        if self.utterances and t - self.utterances[-1].end > _DETECTION_DELAY_S:
            self._split = True

    def current(self, now: float) -> Utterance | None:
        """Return the latest utterance playing by ``now``, or ``None``."""
        for utterance in reversed(self.utterances):
            if utterance.start <= now:
                return utterance
        return None

    def _finished(self, u: Utterance, now: float) -> bool:
        said = self._recorder.bot_said if self._settings.follow_bot_messages else None
        kind, said_at = said or ("", 0.0)
        if kind == BOT_STARTED:
            # VoicEra's own 3 s backup counts from the last sound it sent, so
            # count sound here, not detected speech.
            return now - self._recorder.bot_end >= self._settings.bot_stop_gap_s
        if kind == BOT_STOPPED and said_at >= u.start:
            # An older message belongs to earlier speech.
            return now - u.end >= _DETECTION_DELAY_S
        quiet = now - u.end
        return quiet >= self._settings.bot_stop_gap_s or (
            quiet >= self._settings.turn_check_after_s
            and self._model_says_finished(u, now)
        )

    def _model_says_finished(self, u: Utterance, now: float) -> bool:
        """Ask the turn model once per pause; False until it has answered."""
        if self._turn_model is None or not self._settings.use_turn_model:
            return False
        if self._checked_end != u.end:
            self._drop_check()
            self._checked_end = u.end
            self._check = asyncio.create_task(
                self._turn_model.finished(self._pause_audio(u, now))
            )
            return False
        return self._check is not None and self._check.done() and self._check.result()

    def _drop_check(self) -> None:
        if self._check is not None:
            self._check.cancel()
            self._check = None

    def _pause_audio(self, u: Utterance, now: float) -> bytes:
        rate = self._recorder.rate
        start = max(0.0, u.start - _MODEL_LEAD_S, now - _MODEL_AUDIO_S)
        first = int(start * rate) * 2
        size = int((now - start) * rate) * 2
        # An agent may send nothing while it pauses.
        return self._recorder.bot_audio(first)[:size].ljust(size, b"\x00")

    def _answer(
        self, now: float, asked_from: float, asked_to: float
    ) -> Utterance | None:
        u = self.current(now)
        if u is None or u.cut:
            return None
        return u if u.start >= asked_from and u.end > asked_to else None

    def stopped(self, now: float, *, asked_from: float, asked_to: float) -> bool:
        """Return whether an answer to our line has finished.

        ``asked_from`` and ``asked_to`` are when our line started and ended.
        Speech begun before our line, speech that ended during it, and a reply
        the agent broke off are not answers to it. The messages only decide when
        we speak, never a result.
        """
        u = self.current(now)
        if u is None or not self._finished(u, now):
            return False
        # Finished speech that is no answer to our line must not join the answer
        # that follows.
        self._split = True
        return self._answer(now, asked_from, asked_to) is not None

    def answer_over(self, now: float, *, asked_from: float, asked_to: float) -> bool:
        """Return whether an answer to our line is over, too late to interrupt it."""
        u = self._answer(now, asked_from, asked_to)
        return (
            u is not None
            and now - u.end >= self._settings.give_up_interrupting_s
            and self._finished(u, now)
        )

    def speaking_for(self, now: float, *, since: float) -> float | None:
        """Return seconds the agent has been speaking since ``since``, or ``None``."""
        u = self.current(now)
        if u is None or now - u.end > _DETECTION_DELAY_S:
            return None
        elapsed = now - max(u.start, since)
        return elapsed if elapsed >= 0 else None

    def quiet_for(self, now: float, *, since: float) -> float:
        """Return seconds quiet since ``since`` and the last agent utterance."""
        end = self.utterances[-1].end if self.utterances else since
        return now - max(end, since)

    async def close(self) -> None:
        """Stop a running check and release the turn model."""
        self._drop_check()
        if self._turn_model is not None:
            await self._turn_model.close()
