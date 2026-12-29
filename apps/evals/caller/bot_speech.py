"""Detects when the agent speaks on the recorder's bot track."""

from __future__ import annotations

from pipecat.audio.vad.silero import SileroVADAnalyzer

from apps.evals.caller.recorder import Recorder
from apps.evals.common.config import CallerSettings


class BotSpeech:
    """Tracks agent speech in play time from the recorder's bot track.

    Burst audio counts until it would finish playing.
    """

    # ponytail: only the latest utterance is kept, so a burst holding two utterances
    # shows the later one early.

    def __init__(self, recorder: Recorder, settings: CallerSettings) -> None:
        """Start watching ``recorder``'s bot track using ``settings``.

        Raises ``ValueError`` (via ``SileroVADAnalyzer.set_sample_rate``) if
        ``recorder.rate`` is not 8000 or 16000 Hz.
        """
        self._recorder = recorder
        self._settings = settings
        # Do not use analyze_audio or its state machine: it only moves when audio
        # arrives, and an agent may simply stop sending.
        self._vad = SileroVADAnalyzer(sample_rate=recorder.rate)
        self._vad.set_sample_rate(recorder.rate)
        self._window = self._vad.num_frames_required()
        self._read = 0
        self.start: float | None = None
        """Play time in recorder seconds when the latest agent utterance started."""
        self.end: float | None = None
        """Play time in recorder seconds when the latest agent utterance last spoke."""

    def _is_speech(self, window: bytes) -> bool:
        raw = self._vad.voice_confidence(window)
        confidence = float(raw.item()) if hasattr(raw, "item") else float(raw)
        return confidence >= self._settings.bot_speech_confidence

    def _heard(self, start: float, end: float) -> None:
        if self.end is None or start - self.end >= self._settings.bot_stop_gap_s:
            self.start = start
        self.end = end

    def update(self) -> None:
        """Advance detection over any new complete windows in the bot track."""
        pcm = self._recorder.bot_audio(self._read)
        window_bytes = self._window * 2
        whole = len(pcm) - len(pcm) % window_bytes
        rate = self._recorder.rate
        for pos in range(0, whole, window_bytes):
            if self._is_speech(pcm[pos : pos + window_bytes]):
                offset = (self._read + pos) // 2
                self._heard(offset / rate, (offset + self._window) / rate)
        self._read += whole

    def stopped(self, now: float, since: float) -> bool:
        """Return whether speech after ``since`` has been quiet for the stop gap."""
        return (
            self.end is not None
            and self.end > since
            and now - self.end >= self._settings.bot_stop_gap_s
        )
