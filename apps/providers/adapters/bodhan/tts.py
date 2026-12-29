"""Bodhan IndicSpeak-v2 TTS — streamed WAV from ``POST /v1/audio/speech``.

The request is OpenAI-shaped, but the reply is always WAV and voices are
Bodhan's own roster, so Pipecat's ``OpenAITTSService`` cannot be reused.
Audio is peeled to 16-bit PCM for the pipeline (``add_wav_header=False``).
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from typing import Any

import numpy as np
import soxr
from loguru import logger
from openai import AsyncOpenAI, BadRequestError
from pipecat.frames.frames import ErrorFrame, Frame, TTSAudioRawFrame
from pipecat.services.settings import TTSSettings, is_given
from pipecat.services.tts_service import TTSService
from pipecat.utils.tracing.service_decorators import traced_tts

from apps.providers.runtime_language import language_code, update_tts_settings_with_voice_language

from .catalog import (
    API_BASE_URL,
    DEFAULT_TTS_PACE,
    DEFAULT_TTS_STYLE,
    DEFAULT_TTS_VOICE,
    SAMPLE_RATE,
    TTS_MODEL,
    resolve_wire_language,
    speech_instructions,
    speech_payload,
)

_MAX_SKIP_CHUNK = 1_000_000


class StreamingWavDecoder:
    """Incrementally strip a (possibly streaming) WAV header and emit PCM.

    Streaming WAV responses often write dummy sizes in the RIFF and ``data``
    chunks. The decoder walks chunks until ``data``, records ``fmt`` fields,
    then returns every later byte as PCM. Odd leftover bytes are held until
    the next feed so 16-bit frames stay aligned.
    """

    def __init__(self) -> None:
        self._buf = bytearray()
        self.header_complete = False
        self.sample_rate: int | None = None
        self.channels: int | None = None
        self.bits_per_sample: int | None = None
        self._odd = b""

    def feed(self, data: bytes) -> bytes:
        if self.header_complete:
            return self._align(data)
        if data:
            self._buf.extend(data)
        pcm = self._consume_header()
        if not self.header_complete:
            return b""
        return self._align(pcm)

    def flush(self) -> bytes:
        leftover = self._odd
        self._odd = b""
        return leftover if self.header_complete else b""

    def _align(self, data: bytes) -> bytes:
        if self._odd:
            data = self._odd + data
            self._odd = b""
        if len(data) % 2:
            self._odd = data[-1:]
            data = data[:-1]
        return data

    def _consume_header(self) -> bytes:
        buf = self._buf
        if len(buf) < 12:
            return b""
        if buf[0:4] != b"RIFF" or buf[8:12] != b"WAVE":
            raise ValueError("Bodhan TTS response is not a WAV stream")

        offset = 12
        fmt_seen = False
        while True:
            if len(buf) < offset + 8:
                return b""
            chunk_id = bytes(buf[offset : offset + 4])
            chunk_size = int.from_bytes(buf[offset + 4 : offset + 8], "little")
            payload_start = offset + 8

            if chunk_id == b"data":
                if not fmt_seen:
                    raise ValueError("Bodhan TTS WAV is missing a fmt chunk")
                self.header_complete = True
                pcm = bytes(buf[payload_start:])
                self._buf = bytearray()
                return pcm

            if chunk_size > _MAX_SKIP_CHUNK:
                raise ValueError(
                    f"Bodhan TTS WAV chunk {chunk_id!r} has an unusable size"
                )

            padded = chunk_size + (chunk_size & 1)
            if len(buf) < payload_start + padded:
                return b""

            if chunk_id == b"fmt ":
                if chunk_size < 16:
                    raise ValueError("Bodhan TTS WAV fmt chunk is too small")
                fmt = buf[payload_start : payload_start + 16]
                audio_format = int.from_bytes(fmt[0:2], "little")
                self.channels = int.from_bytes(fmt[2:4], "little")
                self.sample_rate = int.from_bytes(fmt[4:8], "little")
                self.bits_per_sample = int.from_bytes(fmt[14:16], "little")
                if audio_format != 1:
                    raise ValueError("Bodhan TTS WAV is not PCM")
                if self.channels != 1:
                    raise ValueError("Bodhan TTS WAV is not mono")
                if self.bits_per_sample != 16:
                    raise ValueError("Bodhan TTS WAV is not 16-bit PCM")
                fmt_seen = True

            offset = payload_start + padded


class SentenceResampler:
    """Resample one sentence to the call's rate, however slowly its audio arrives.

    Pipecat's transport resampler resets itself when pieces are more than 0.2 s
    apart. Bodhan delivers half a second of audio about every 0.37 s, so it reset
    on each piece, dropping ~19 ms of speech (~87 ms on 8 kHz phone calls) with a
    click. One of these per sentence keeps its state until ``finish()``.
    """

    def __init__(self, in_rate: int, out_rate: int) -> None:
        self._stream = (
            None
            if in_rate == out_rate
            else soxr.ResampleStream(in_rate, out_rate, 1, dtype="int16", quality="HQ")
        )

    def feed(self, pcm: bytes) -> bytes:
        if self._stream is None or not pcm:
            return pcm
        return self._stream.resample_chunk(np.frombuffer(pcm, dtype=np.int16)).tobytes()

    def finish(self) -> bytes:
        """The end of the sentence, which the filter is still holding."""
        if self._stream is None:
            return b""
        return self._stream.resample_chunk(np.empty(0, dtype=np.int16), last=True).tobytes()


class BodhanTTSService(TTSService):
    """Stream PCM from Bodhan IndicSpeak-v2 ``POST /v1/audio/speech``."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = TTS_MODEL,
        voice: str = DEFAULT_TTS_VOICE,
        language: str = "hi",
        style: str | None = DEFAULT_TTS_STYLE,
        pace: str | None = DEFAULT_TTS_PACE,
        sample_rate: int | None = None,
        **kwargs,
    ):
        key = api_key.strip()
        if not key:
            raise ValueError("BodhanTTSService requires tts_api_key")

        rate = sample_rate if sample_rate is not None else SAMPLE_RATE
        if rate != SAMPLE_RATE:
            logger.warning(
                "Bodhan TTS native rate is {}Hz; requested {}Hz may play at the wrong speed",
                SAMPLE_RATE,
                rate,
            )

        super().__init__(
            sample_rate=rate,
            push_start_frame=True,
            push_stop_frames=True,
            **kwargs,
        )

        # The call's rate (16 kHz browser, 8 kHz phone); known at setup.
        self._output_rate = rate
        self._client = AsyncOpenAI(api_key=key, base_url=API_BASE_URL)
        self._model = model
        self._voice = voice.strip()
        self._language = language.strip().lower()
        self._style = style.strip() if style else None
        self._pace = pace.strip() if pace else None
        self._instructions = speech_instructions(
            language=self._language,
            style=self._style,
            pace=self._pace,
        )

        logger.info(
            "Bodhan TTS initialized | model={} voice={} language={} style={} pace={}",
            self._model,
            self._voice,
            self._language,
            self._style,
            self._pace,
        )

    async def setup(self, setup) -> None:
        await super().setup(setup)
        self._output_rate = setup.audio_out_sample_rate or self.sample_rate

    def can_generate_metrics(self) -> bool:
        return True

    def _rebuild_instructions(self) -> None:
        self._instructions = speech_instructions(
            language=self._language,
            style=self._style,
            pace=self._pace,
        )

    async def _update_settings(self, delta: TTSSettings) -> dict[str, Any]:
        """Apply a runtime settings change, such as a mid-call language switch."""
        if is_given(delta.language) and delta.language is not None:
            delta.language = resolve_wire_language(
                self._model,
                language_code(delta.language),
                kind="tts",
            )
        changed = await update_tts_settings_with_voice_language(
            self, delta, super_update=super()._update_settings
        )
        extra = getattr(delta, "extra", None)
        if isinstance(extra, dict):
            if extra.get("style"):
                self._style = str(extra["style"])
            if extra.get("pace"):
                self._pace = str(extra["pace"])
        self._rebuild_instructions()
        return changed

    def _request_params(self, text: str) -> dict[str, str]:
        return speech_payload(
            text=text,
            model=self._model,
            voice=self._voice,
            language=self._language,
            style=self._style,
            pace=self._pace,
        )

    @traced_tts
    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame, None]:
        if not text.strip():
            return

        if not self._voice:
            yield ErrorFrame(error="Bodhan TTS voice must be specified")
            return

        try:
            async with self._client.audio.speech.with_streaming_response.create(
                **self._request_params(text)
            ) as response:
                if response.status_code != 200:
                    error = await response.text()
                    logger.error(
                        "Bodhan TTS error getting audio (status: {}, error: {})",
                        response.status_code,
                        error,
                    )
                    yield ErrorFrame(
                        error=(
                            f"Error getting audio (status: {response.status_code}, "
                            f"error: {error})"
                        )
                    )
                    return

                decoder = StreamingWavDecoder()
                resampler = SentenceResampler(self.sample_rate, self._output_rate)
                await self.start_tts_usage_metrics(text)

                async for chunk in response.iter_bytes(self.chunk_size):
                    if not chunk:
                        continue
                    try:
                        pcm = decoder.feed(chunk)
                    except ValueError as exc:
                        yield ErrorFrame(error=str(exc))
                        return
                    if (
                        decoder.header_complete
                        and decoder.sample_rate
                        and decoder.sample_rate != self.sample_rate
                    ):
                        logger.error(
                            "Bodhan TTS served {}Hz audio but the pipeline expects {}Hz; "
                            "it will play at the wrong speed",
                            decoder.sample_rate,
                            self.sample_rate,
                        )
                    pcm = resampler.feed(pcm)
                    if pcm:
                        await self.stop_ttfb_metrics()
                        yield TTSAudioRawFrame(
                            pcm,
                            self._output_rate,
                            1,
                            context_id=context_id,
                        )

                # A leftover single byte is half a sample: nothing to play.
                tail = resampler.finish()
                if not decoder.header_complete:
                    yield ErrorFrame(error="Bodhan TTS WAV stream ended before the header")
                    return
                if tail:
                    await self.stop_ttfb_metrics()
                    yield TTSAudioRawFrame(
                        tail,
                        self._output_rate,
                        1,
                        context_id=context_id,
                    )
        except BadRequestError as exc:
            logger.error("Bodhan TTS bad request | context_id={} error={}", context_id, exc)
            yield ErrorFrame(error=f"Unknown error occurred: {exc}")
        except Exception as exc:
            logger.error("Bodhan TTS error | context_id={} error={}", context_id, exc)
            yield ErrorFrame(error=f"TTS error: {exc}")
