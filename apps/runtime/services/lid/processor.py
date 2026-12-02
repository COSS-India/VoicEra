"""Anuvani-LID gate: on user stop → LID → set language → send full audio to STT."""

from __future__ import annotations

from typing import Any

from loguru import logger
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADAnalyzer, VADParams, VADState
from pipecat.frames.frames import (
    CancelFrame,
    EndFrame,
    Frame,
    InputAudioRawFrame,
    StartFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

from apps.runtime.services.language_switch.frames import LanguageSwitchFrame
from apps.runtime.services.lid.client import AnuvaniLidClient
from apps.runtime.services.lid.config import AnuvaniLidSettings
from apps.runtime.services.lid.labels import resolve_configured_language


class AnuvaniLidProcessor(FrameProcessor):
    """Gate inbound speech through Anuvani-LID before STT.

    1. Buffer audio while the user is speaking.
    2. When they stop → send the full buffer to Anuvani-LID (if long enough).
    3. Switch STT/TTS/LLM to that language when it matches the agent config.
    4. Send the same full audio to STT for transcription.
    """

    def __init__(
        self,
        *,
        settings: AnuvaniLidSettings,
        configured_languages: list[str],
        stt_switcher: Any,
        sample_rate: int,
        vad_params: VADParams | None = None,
        vad_analyzer: VADAnalyzer | None = None,
    ) -> None:
        super().__init__()
        self._settings = settings
        self._configured = [str(x).strip() for x in configured_languages if str(x).strip()]
        self._configured_set = set(self._configured)
        self._stt_switcher = stt_switcher
        self._sample_rate = sample_rate
        self._client = AnuvaniLidClient(settings)

        self._vad = vad_analyzer or SileroVADAnalyzer(
            sample_rate=sample_rate,
            params=vad_params or VADParams(),
        )
        self._vad_state = VADState.QUIET
        self._buffer: list[InputAudioRawFrame] = []
        self._buffered_bytes = 0
        self._holding = False
        self._utterance_id = 0

    def _active_language(self) -> str:
        return str(getattr(self._stt_switcher, "active_language", "") or "").strip()

    def _active_stt(self) -> Any | None:
        strategy = getattr(self._stt_switcher, "strategy", None)
        return getattr(strategy, "active_service", None) if strategy is not None else None

    def _speech_seconds(self) -> float:
        if self._sample_rate <= 0 or self._buffered_bytes <= 0:
            return 0.0
        return self._buffered_bytes / (2.0 * float(self._sample_rate))

    async def cleanup(self) -> None:
        await super().cleanup()
        await self._client.aclose()

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)

        if direction != FrameDirection.DOWNSTREAM:
            await self.push_frame(frame, direction)
            return

        if isinstance(frame, StartFrame):
            try:
                self._vad.set_sample_rate(self._sample_rate)
            except Exception:  # noqa: BLE001
                pass
            await self.push_frame(frame, direction)
            return

        if isinstance(frame, (EndFrame, CancelFrame)):
            if self._holding and self._buffer:
                await self._on_user_stopped()
            else:
                self._reset()
            await self.push_frame(frame, direction)
            return

        if not isinstance(frame, InputAudioRawFrame):
            await self.push_frame(frame, direction)
            return

        await self._handle_audio(frame)

    async def _handle_audio(self, frame: InputAudioRawFrame) -> None:
        if frame.sample_rate and frame.sample_rate != self._sample_rate:
            self._sample_rate = int(frame.sample_rate)
            try:
                self._vad.set_sample_rate(self._sample_rate)
            except Exception:  # noqa: BLE001
                pass

        prev = self._vad_state
        try:
            self._vad_state = await self._vad.analyze_audio(frame.audio)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Anuvani LID VAD failed: {}", exc)
            await self.push_frame(frame, FrameDirection.DOWNSTREAM)
            return

        in_speech = self._vad_state != VADState.QUIET

        # Speech started → begin buffering (do not send to STT yet).
        if prev == VADState.QUIET and in_speech:
            self._utterance_id += 1
            self._holding = True
            self._buffer = [frame]
            self._buffered_bytes = len(frame.audio)
            return

        # Still speaking → keep buffering.
        if self._holding or in_speech:
            self._holding = True
            self._buffer.append(frame)
            self._buffered_bytes += len(frame.audio)

            # User stopped → LID then STT with full audio.
            if prev != VADState.QUIET and self._vad_state == VADState.QUIET:
                await self._on_user_stopped()
            return

        # Silence between turns.
        await self.push_frame(frame, FrameDirection.DOWNSTREAM)

    async def _on_user_stopped(self) -> None:
        """user stop → LID → language → full audio to STT."""
        frames = list(self._buffer)
        duration = self._speech_seconds()
        utterance = self._utterance_id
        self._reset()

        if not frames:
            return

        language: str | None = None
        if duration >= self._settings.min_seconds:
            language = await self._identify_language(
                frames, utterance=utterance, duration=duration
            )
        else:
            logger.debug(
                "Anuvani LID: skip (speech {:.2f}s < {:.2f}s); keep active language={}",
                duration,
                self._settings.min_seconds,
                self._active_language(),
            )

        # 1) Apply STT language synchronously before ASR.
        # push_frame(LanguageSwitchFrame) alone is queued by Pipecat and races
        # with direct _handle_user_stopped_speaking, so the utterance was still
        # transcribed under the previous language.
        switched = False
        if language and language in self._configured_set and language != self._active_language():
            logger.info("Anuvani LID: switching pipeline language → {}", language)
            apply = getattr(self._stt_switcher, "apply_language", None)
            if apply is not None:
                switched = bool(await apply(language))
            else:
                switched = True

        # 2) Send the entire buffered utterance to STT (now on the LID language).
        await self._send_full_audio_to_stt(frames)

        # 3) Propagate LanguageSwitchFrame for TTS/LLM switchers downstream.
        # STT switcher will no-op if already applied above.
        if switched and language:
            await self.push_frame(
                LanguageSwitchFrame(language=language),
                FrameDirection.DOWNSTREAM,
            )

    async def _identify_language(
        self,
        frames: list[InputAudioRawFrame],
        *,
        utterance: int,
        duration: float,
    ) -> str | None:
        pcm = b"".join(f.audio for f in frames)
        logger.info(
            "Anuvani LID: user stopped — identifying utterance={} duration={:.2f}s",
            utterance,
            duration,
        )
        prediction = await self._client.identify(
            pcm,
            sample_rate=self._sample_rate,
            num_channels=frames[0].num_channels if frames else 1,
        )
        if prediction is None:
            logger.warning("Anuvani LID: no prediction")
            return None
        if prediction.score < self._settings.min_score:
            logger.info(
                "Anuvani LID: low score {}={:.3f}; keep current language",
                prediction.language,
                prediction.score,
            )
            return None

        resolved = resolve_configured_language(prediction.language, self._configured)
        if resolved is None:
            logger.info(
                "Anuvani LID: {!r} not in agent languages {}; keep current",
                prediction.language,
                self._configured,
            )
            return None

        logger.info(
            "Anuvani LID: {} ({:.3f}) → {}",
            prediction.language,
            prediction.score,
            resolved,
        )
        return resolved

    async def _send_full_audio_to_stt(self, frames: list[InputAudioRawFrame]) -> None:
        """Transcribe the full held audio, then pass frames to the aggregator."""
        stt = self._active_stt()
        handle_stop = getattr(stt, "_handle_user_stopped_speaking", None) if stt else None

        if stt is not None and handle_stop is not None and hasattr(stt, "_audio_buffer"):
            pcm = bytearray()
            for frame in frames:
                pcm.extend(frame.audio)
            stt._audio_buffer = pcm
            stt._user_speaking = False
            logger.info(
                "Anuvani LID: sending full audio to STT bytes={} language={}",
                len(pcm),
                getattr(stt, "_language", None),
            )
            await handle_stop(VADUserStoppedSpeakingFrame(stop_secs=0.0))

            # Pass audio downstream for turn/VAD bookkeeping without re-running STT.
            # Clear the segmented buffer after each push so leftover PCM is not kept.
            stt._user_speaking = False
            stt._audio_buffer = bytearray()
            for frame in frames:
                await self.push_frame(frame, FrameDirection.DOWNSTREAM)
                stt._audio_buffer = bytearray()
                stt._user_speaking = False
            return

        # Non-segmented STT fallback: just push the audio.
        for frame in frames:
            await self.push_frame(frame, FrameDirection.DOWNSTREAM)

    def _reset(self) -> None:
        self._buffer.clear()
        self._buffered_bytes = 0
        self._holding = False
