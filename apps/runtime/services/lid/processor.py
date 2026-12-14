"""Generic LID gate: on user stop → identify → set language → send full audio to STT."""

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
from apps.runtime.services.lid.backend import LidBackend
from apps.runtime.services.lid.config import LidSettings
from apps.runtime.services.lid.labels import BHASHALID_LABELS, resolve_configured_language


_LABEL_MAPS: dict[str, dict[str, str]] = {
    "bhashalid": BHASHALID_LABELS,
}


class LidGateProcessor(FrameProcessor):
    """Hold inbound speech, identify language, then release the utterance to STT.

    1. Buffer audio while the user is speaking.
    2. On stop → LID (if long enough).
    3. Switch STT/TTS/LLM when the label matches the agent config.
    4. Send the same full audio to STT for transcription.
    """

    def __init__(
        self,
        *,
        settings: LidSettings,
        backend: LidBackend,
        configured_languages: list[str],
        stt_switcher: Any,
        sample_rate: int,
        vad_params: VADParams | None = None,
        vad_analyzer: VADAnalyzer | None = None,
        label_mapping: dict[str, str] | None = None,
    ) -> None:
        super().__init__()
        self._settings = settings
        self._backend = backend
        self._configured = [str(x).strip() for x in configured_languages if str(x).strip()]
        self._configured_set = set(self._configured)
        self._stt_switcher = stt_switcher
        self._sample_rate = sample_rate
        self._label_mapping = label_mapping or _LABEL_MAPS.get(
            settings.label_map, BHASHALID_LABELS
        )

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
        await self._backend.aclose()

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
            logger.warning("LID VAD failed: {}", exc)
            await self.push_frame(frame, FrameDirection.DOWNSTREAM)
            return

        in_speech = self._vad_state != VADState.QUIET

        if prev == VADState.QUIET and in_speech:
            self._utterance_id += 1
            self._holding = True
            self._buffer = [frame]
            self._buffered_bytes = len(frame.audio)
            return

        if self._holding or in_speech:
            self._holding = True
            self._buffer.append(frame)
            self._buffered_bytes += len(frame.audio)

            if prev != VADState.QUIET and self._vad_state == VADState.QUIET:
                await self._on_user_stopped()
            return

        await self.push_frame(frame, FrameDirection.DOWNSTREAM)

    async def _on_user_stopped(self) -> None:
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
                "LID: skip (speech {:.2f}s < {:.2f}s); keep active language={}",
                duration,
                self._settings.min_seconds,
                self._active_language(),
            )

        # Apply STT language before ASR so the buffered utterance is not raced
        # against a queued LanguageSwitchFrame.
        switched = False
        if language and language in self._configured_set and language != self._active_language():
            logger.info("LID: switching pipeline language → {}", language)
            apply = getattr(self._stt_switcher, "apply_language", None)
            if apply is not None:
                switched = bool(await apply(language))
            else:
                switched = True

        await self._send_full_audio_to_stt(frames)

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
            "LID: user stopped — identifying utterance={} duration={:.2f}s",
            utterance,
            duration,
        )
        prediction = await self._backend.identify(
            pcm,
            sample_rate=self._sample_rate,
            num_channels=frames[0].num_channels if frames else 1,
        )
        if prediction is None:
            logger.warning("LID: no prediction")
            return None
        if prediction.score < self._settings.min_score:
            logger.info(
                "LID: low score {}={:.3f}; keep current language",
                prediction.language,
                prediction.score,
            )
            return None

        resolved = resolve_configured_language(
            prediction.language, self._configured, self._label_mapping
        )
        if resolved is None:
            logger.info(
                "LID: {!r} not in agent languages {}; keep current",
                prediction.language,
                self._configured,
            )
            return None

        logger.info(
            "LID: {} ({:.3f}) → {}",
            prediction.language,
            prediction.score,
            resolved,
        )
        return resolved

    async def _send_full_audio_to_stt(self, frames: list[InputAudioRawFrame]) -> None:
        stt = self._active_stt()
        handle_stop = getattr(stt, "_handle_user_stopped_speaking", None) if stt else None

        if stt is not None and handle_stop is not None and hasattr(stt, "_audio_buffer"):
            pcm = bytearray()
            for frame in frames:
                pcm.extend(frame.audio)
            stt._audio_buffer = pcm
            stt._user_speaking = False
            logger.info(
                "LID: sending full audio to STT bytes={} language={}",
                len(pcm),
                getattr(stt, "_language", None),
            )
            await handle_stop(VADUserStoppedSpeakingFrame(stop_secs=0.0))

            stt._user_speaking = False
            stt._audio_buffer = bytearray()
            for frame in frames:
                await self.push_frame(frame, FrameDirection.DOWNSTREAM)
                stt._audio_buffer = bytearray()
                stt._user_speaking = False
            return

        for frame in frames:
            await self.push_frame(frame, FrameDirection.DOWNSTREAM)

    def _reset(self) -> None:
        self._buffer.clear()
        self._buffered_bytes = 0
        self._holding = False
