"""Indic Nemotron native WebSocket STT service for Pipecat."""

from __future__ import annotations

import asyncio
import json
import os
import time
from collections import deque
from typing import Any, AsyncGenerator, Optional
from urllib.parse import urlencode

from loguru import logger
from pipecat.audio.utils import create_stream_resampler
from pipecat.frames.frames import (
    CancelFrame,
    EndFrame,
    ErrorFrame,
    Frame,
    InterimTranscriptionFrame,
    StartFrame,
    TranscriptionFrame,
    UserMuteStoppedFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.settings import STTSettings
from pipecat.services.stt_service import STTService
from pipecat.utils.time import time_now_iso8601

from apps.providers.runtime_language import update_stt_settings_with_language

try:
    import websockets
except ModuleNotFoundError as e:
    logger.error("Exception: {}", e)
    logger.error("Install with: pip install websockets")
    raise Exception(f"Missing module: {e}") from e

from .catalog import SAMPLE_RATE, STT_MODEL

# How long to drop the server's transcripts after asking it to reset, if its
# ``session_reset`` answer never comes (an older model server, say).
RESET_ACK_TIMEOUT_SECONDS = 2.0

# Audio goes to the server in pieces of this many ms (16 kHz, 16-bit mono), not
# frame by frame. Pipecat hands over 20 ms frames: 50 websocket messages a second
# per call, which floods the server's single message loop at 20-40 calls (finals
# arrive seconds late, flush_eos times out, turns are lost). 160 ms is the
# server's own wire chunk and cuts messages 8x. 0 = send every frame as before.
SEND_CHUNK_MS = int(os.getenv("NEMOTRON_SEND_CHUNK_MS", "160"))
# 1 = wait for each final inside process_frame, as before. While that wait runs,
# the call's later audio queues behind it, so one slow final backs up the whole
# call. 0 = send flush_eos and carry on; the final is pushed when it arrives.
FLUSH_BLOCKING = os.getenv("NEMOTRON_FLUSH_BLOCKING", "0").strip() == "1"
FLUSH_TIMEOUT_S = 5.0


class IndicNemotronSTTService(STTService):
    """Stream PCM to model-server ``/v1/asr/ws``; Silero commits turns via ``flush_eos``.

    Server-side VAD is left off (``NEMOTRON_VAD=0``). Partials stream while the
    user speaks; a final transcript is requested only on
    ``VADUserStoppedSpeakingFrame`` — matching Deepgram ``Finalize`` and
    ``OpenAIRealtimeSTTService(turn_detection=False)`` buffer commit.

    While the caller is muted (the greeting), the server still hears the line:
    our own greeting echoing back, or the caller talking over it. Voice
    activity is muted too, so no flush ever commits that text, and the server
    kept re-sending it as a partial after the caller was unmuted. That started
    a caller turn that never ended on a silent line (2-minute calls, campaign
    2, 9 Dec) and put stale words in front of real first answers. So when the
    caller is unmuted (``UserMuteStoppedFrame``), the server is told to reset,
    and anything it sends before confirming (``session_reset``) is dropped.
    """

    def __init__(
        self,
        *,
        ws_url: str,
        language: str = "hi",
        sample_rate: int | None = None,
        **kwargs,
    ):
        super().__init__(
            sample_rate=sample_rate,
            settings=STTSettings(model=STT_MODEL, language=language.strip().lower()),
            **kwargs,
        )

        self._ws_url = ws_url.rstrip("/")
        self._language = language.strip().lower()
        self._target_sample_rate = SAMPLE_RATE
        self._resampler = create_stream_resampler()

        self._websocket = None
        self._receiver_task: Optional[asyncio.Task] = None
        self._send_lock = asyncio.Lock()
        self._flush_lock = asyncio.Lock()
        self._closed = False
        self._ready = asyncio.Event()
        self._pending_final: str = ""
        # Loop time until which transcripts are dropped (pending reset); 0 = none.
        self._discard_until: float = 0.0
        # Outgoing audio not yet sent, and the size it is sent in.
        self._tx_buf = bytearray()
        self._tx_chunk = max(0, SEND_CHUNK_MS) * self._target_sample_rate // 1000 * 2
        # One (event, sent_at) per flush_eos still waiting for its final, oldest
        # first. Finals come back in order, so each final completes the oldest.
        self._flush_waits: deque[tuple[asyncio.Event, float]] = deque()
        self._flush_tasks: set[asyncio.Task] = set()

        logger.info(
            "Indic Nemotron STT initialized | ws_url={} language={} send_chunk_ms={} flush_blocking={}",
            self._ws_url,
            self._language,
            SEND_CHUNK_MS,
            FLUSH_BLOCKING,
        )

    def _connection_url(self) -> str:
        sep = "&" if "?" in self._ws_url else "?"
        return f"{self._ws_url}{sep}{urlencode({'language': self._language})}"

    async def _send_json(self, payload: dict) -> None:
        if not self._websocket:
            raise RuntimeError("Nemotron websocket is not connected")
        async with self._send_lock:
            await self._websocket.send(json.dumps(payload))

    async def _send_pcm(self, pcm: bytes) -> None:
        if not self._websocket or not pcm:
            return
        async with self._send_lock:
            await self._websocket.send(pcm)

    async def _send_buffered(self, pcm: bytes, *, force: bool = False) -> None:
        """Queue ``pcm`` and send whole chunks; ``force`` sends what is left too.

        A piece leaves the buffer only once it is sent, so a failed send loses
        nothing.
        """
        if pcm:
            self._tx_buf.extend(pcm)
        size = self._tx_chunk
        if size <= 0 or force:
            size = size if size > 0 else len(self._tx_buf)
        while self._tx_buf and (len(self._tx_buf) >= size or force or self._tx_chunk <= 0):
            n = min(size, len(self._tx_buf))
            await self._send_pcm(bytes(self._tx_buf[:n]))
            del self._tx_buf[:n]

    def _release_flush_waits(self) -> None:
        while self._flush_waits:
            self._flush_waits.popleft()[0].set()

    async def _connect(self) -> None:
        if self._websocket or self._closed:
            return

        uri = self._connection_url()
        logger.info("Connecting to Indic Nemotron ASR at {}", uri)
        self._ready.clear()
        self._websocket = await websockets.connect(uri, ping_interval=20, ping_timeout=20)
        self._receiver_task = asyncio.create_task(self._receive_handler())
        try:
            await asyncio.wait_for(self._ready.wait(), timeout=10.0)
        except asyncio.TimeoutError:
            await self._disconnect()
            raise RuntimeError("Nemotron ASR websocket did not become ready")

    async def _disconnect(self) -> None:
        task = self._receiver_task
        self._receiver_task = None
        ws = self._websocket
        self._websocket = None
        self._ready.clear()
        self._release_flush_waits()
        for t in list(self._flush_tasks):
            t.cancel()
        self._flush_tasks.clear()

        if task and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        if ws is not None:
            try:
                await ws.close()
            except Exception:
                pass

    async def _receive_handler(self) -> None:
        assert self._websocket is not None
        try:
            async for message in self._websocket:
                if isinstance(message, (bytes, bytearray)):
                    continue
                try:
                    data = json.loads(message)
                except json.JSONDecodeError:
                    logger.debug("Nemotron sent non-JSON message: {}", message)
                    continue

                if "error" in data and "text" not in data:
                    logger.error("Nemotron ASR error: {}", data["error"])
                    await self.push_frame(ErrorFrame(f"Nemotron ASR error: {data['error']}"))
                    continue

                status = data.get("status")
                if status == "session_reset":
                    self._discard_until = 0.0
                    continue
                if status == "ready":
                    self._ready.set()
                    continue
                if status in (
                    "hello_ack",
                    "sample_rate_mismatch",
                    "language_updated",
                    "language_rejected",
                    "audio_rate_warning",
                    "language_detected",
                ):
                    if status == "language_rejected":
                        logger.error(
                            "Nemotron rejected language {}: {}",
                            data.get("language"),
                            data.get("error"),
                        )
                    elif status == "audio_rate_warning":
                        logger.warning(
                            "Nemotron audio rate warning | ratio={} implied={}",
                            data.get("ratio"),
                            data.get("implied_sample_rate"),
                        )
                    continue

                text = str(data.get("text") or "").strip()
                if not text and "is_final" not in data:
                    continue
                if self._discard_until and asyncio.get_running_loop().time() < self._discard_until:
                    # Heard before the reset: the greeting period. The server
                    # answers in order, so nothing said after it lands here.
                    continue
                self._discard_until = 0.0

                is_final = bool(data.get("is_final", False))
                if is_final:
                    self._pending_final = text
                    if self._flush_waits:
                        event, sent_at = self._flush_waits.popleft()
                        event.set()
                        # Asked again because one flush's final can arrive after
                        # the next flush was sent; each of them is final.
                        self.request_finalize()
                        self.confirm_finalize()
                        logger.debug(
                            "Nemotron final {:.0f} ms after flush (server {} ms) chars={} still_waiting={}",
                            (time.monotonic() - sent_at) * 1000,
                            data.get("latency_ms"),
                            len(text),
                            len(self._flush_waits),
                        )
                    if text:
                        await self.stop_ttfb_metrics()
                        await self.push_frame(
                            TranscriptionFrame(
                                text=text,
                                user_id="",
                                timestamp=time_now_iso8601(),
                            )
                        )
                        await self.stop_processing_metrics()
                elif text:
                    await self.stop_ttfb_metrics()
                    await self.push_frame(
                        InterimTranscriptionFrame(
                            text=text,
                            user_id="",
                            timestamp=time_now_iso8601(),
                        )
                    )
        except asyncio.CancelledError:
            raise
        except Exception as e:
            if not self._closed:
                logger.error("Nemotron ASR receive error: {}", e)
                await self.push_frame(ErrorFrame(f"Nemotron ASR receive failed: {e}"))
        finally:
            self._ready.clear()
            self._release_flush_waits()

    async def _await_final(self, event: asyncio.Event) -> None:
        try:
            await asyncio.wait_for(event.wait(), timeout=FLUSH_TIMEOUT_S)
        except asyncio.TimeoutError:
            logger.warning("Nemotron flush_eos timed out waiting for final transcript")

    async def _flush_utterance(self, *, wait: bool | None = None) -> None:
        """Send the buffered tail and ``flush_eos``; the final arrives via the receiver.

        ``wait`` (default ``NEMOTRON_FLUSH_BLOCKING``) holds this call until the
        final arrives or 5 s pass. Without it the wait runs in the background, so
        the call's audio keeps flowing and a second flush is never skipped.
        """
        if not self._websocket:
            return
        wait = FLUSH_BLOCKING if wait is None else wait
        if wait and self._flush_lock.locked():
            return
        async with self._flush_lock if wait else _NoLock():
            self._pending_final = ""
            event = asyncio.Event()
            self._flush_waits.append((event, time.monotonic()))
            self.request_finalize()
            await self._send_buffered(b"", force=True)
            await self._send_json({"action": "flush_eos"})
            if wait:
                await self._await_final(event)
            else:
                task = asyncio.create_task(self._await_final(event))
                self._flush_tasks.add(task)
                task.add_done_callback(self._flush_tasks.discard)

    async def _reset_session(self) -> None:
        """Drop what the server heard so far (the greeting period) and start clean."""
        if not self._websocket or self._closed:
            return
        self._discard_until = asyncio.get_running_loop().time() + RESET_ACK_TIMEOUT_SECONDS
        # Audio still waiting to be sent is from the greeting period too, and a
        # final asked for before the reset will be dropped, so nobody waits for it.
        self._tx_buf.clear()
        self._release_flush_waits()
        try:
            await self._send_json({"action": "reset"})
        except Exception:
            self._discard_until = 0.0  # not reset: keep what comes next
            raise
        logger.info("Caller unmuted: Nemotron reset, dropping what it heard during the greeting")

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)

        if isinstance(frame, UserMuteStoppedFrame):
            try:
                await self._reset_session()
            except Exception as e:
                logger.error("Nemotron reset on unmute failed: {}", e)
        elif isinstance(frame, VADUserStartedSpeakingFrame):
            await self.start_ttfb_metrics()
            await self.start_processing_metrics()
        elif isinstance(frame, VADUserStoppedSpeakingFrame):
            # Commit only on Silero VAD stop — same as Deepgram Finalize and
            # OpenAIRealtimeSTTService(turn_detection=False) commit.
            # Do NOT flush on UserStoppedSpeakingFrame: that is the aggregator's
            # turn-stop after a final was already consumed; flushing again
            # re-emits a short final and starts another turn (interrupt loop).
            try:
                await self._flush_utterance()
            except Exception as e:
                logger.error("Nemotron flush on VAD stop failed: {}", e)
                await self.push_frame(ErrorFrame(f"Nemotron flush failed: {e}"))

    async def start(self, frame: StartFrame):
        await super().start(frame)
        self._closed = False
        try:
            await self._connect()
        except Exception as e:
            logger.error("Failed to connect Indic Nemotron STT: {}", e)
            await self.push_frame(ErrorFrame(f"Nemotron STT connect failed: {e}"))

    async def stop(self, frame: EndFrame):
        self._closed = True
        try:
            if self._websocket:
                await self._flush_utterance(wait=True)
        finally:
            await self._disconnect()
            await super().stop(frame)

    async def cancel(self, frame: CancelFrame):
        self._closed = True
        await self._disconnect()
        await super().cancel(frame)

    async def run_stt(self, audio: bytes) -> AsyncGenerator[Frame, None]:
        if not audio or self._closed:
            return

        if not self._websocket:
            try:
                await self._connect()
            except Exception as e:
                yield ErrorFrame(f"Nemotron STT connect failed: {e}")
                return

        outgoing = audio
        pipeline_rate = self.sample_rate or self._target_sample_rate
        if pipeline_rate != self._target_sample_rate:
            outgoing = await self._resampler.resample(
                audio, pipeline_rate, self._target_sample_rate
            )
        if not outgoing:
            return

        try:
            await self._send_buffered(outgoing)
        except websockets.exceptions.ConnectionClosed as e:
            # The server closes streams idle for 30 s (session reaper). Reopen
            # once and resend what is still buffered (a piece leaves the buffer
            # only once it is sent), instead of failing every frame for the
            # rest of the call.
            logger.warning("Nemotron STT stream closed ({}); reconnecting", e)
            try:
                await self._disconnect()
                await self._connect()
                await self._send_buffered(b"")
            except Exception as e2:
                logger.error("Nemotron STT reconnect failed: {}", e2)
                yield ErrorFrame(f"Nemotron STT reconnect failed: {e2}")
                return
        except Exception as e:
            logger.error("Nemotron STT send error: {}", e)
            yield ErrorFrame(f"Nemotron STT send failed: {e}")
            return

        yield None

    async def set_language(self, language: str):
        wire = language.strip().lower()
        logger.info("Switching Indic Nemotron language to: {}", wire)
        self._language = wire
        if self._websocket:
            # Audio said before the switch belongs to the old language.
            await self._send_buffered(b"", force=True)
            await self._send_json({"action": "set_language", "language": wire})

    async def _update_settings(self, delta: STTSettings) -> dict[str, Any]:
        """Apply runtime settings; forward language changes to the websocket."""
        return await update_stt_settings_with_language(
            self, delta, super_update=super()._update_settings
        )

    def can_generate_metrics(self) -> bool:
        return True


class _NoLock:
    async def __aenter__(self):
        return None

    async def __aexit__(self, *exc):
        return False
