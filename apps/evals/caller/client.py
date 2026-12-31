"""WebSocket caller client for VoicEra agents."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import Any, Self

from loguru import logger
from pipecat.frames.frames import Frame, OutputAudioRawFrame
from pipecat.serializers.protobuf import ProtobufFrameSerializer
from pipecat.transports.websocket.client import (
    WebsocketClientCallbacks,
    WebsocketClientParams,
    WebsocketClientSession,
)
from pipecat.utils.asyncio.task_manager import TaskManager
from websockets.exceptions import WebSocketException

FRAME_SAMPLES = 512  # S1-R4
_FRAME_BYTES = FRAME_SAMPLES * 2
RESTART_AFTER_S = 0.2
CLOSE_TIMEOUT_S = 2


class ConnectFailed(Exception):
    """The WebSocket connection could not be opened."""


class CallClosed(Exception):
    """Audio was sent after the connection closed."""


class CannotPlayLine(Exception):
    """A scripted line can no longer start when the script asks for it."""


def split_frames(pcm: bytes) -> list[bytes]:
    """PCM16 mono cut into 512-sample frames; the last one is padded with silence."""
    return [
        pcm[i : i + _FRAME_BYTES].ljust(_FRAME_BYTES, b"\x00")
        for i in range(0, len(pcm), _FRAME_BYTES)
    ]


class CallConnection:
    """One WebSocket call to an agent. async context manager.

    An on_frame error ends the call and is raised to the caller.
    """

    def __init__(
        self,
        url: str,
        *,
        rate: int,
        on_frame: Callable[[Frame, float], None],
    ) -> None:
        self._url = url
        self._rate = rate
        self._on_frame = on_frame
        self._serializer = ProtobufFrameSerializer()
        self._session: WebsocketClientSession | None = None
        self._ws: Any = None
        self._connected = False
        self._leaving = False
        self._next_due: float | None = None
        self.closed = asyncio.Event()
        self.close_code: int | None = None
        self._callback_error: Exception | None = None

    async def __aenter__(self) -> Self:
        callbacks = WebsocketClientCallbacks(
            on_connected=self._on_connected,
            on_disconnected=self._on_disconnected,
            on_message=self._on_message,
        )
        session = WebsocketClientSession(
            self._url,
            WebsocketClientParams(serializer=self._serializer),
            callbacks,
            "CallConnection",
        )
        await session.setup(TaskManager())
        try:
            await session.connect()
        except (OSError, WebSocketException) as exc:
            raise ConnectFailed(f"failed to connect to {self._url}") from exc
        if not self._connected:
            raise ConnectFailed(f"timed out connecting to {self._url}")
        self._session = session
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: object,
    ) -> None:
        try:
            await self._leave()
        finally:
            self.closed.set()
        if exc_type is None and self._callback_error is not None:
            raise self._callback_error

    async def _leave(self) -> None:
        self._leaving = True
        # Close while Pipecat's receive task still reads so the close handshake can finish.
        if self._ws is not None:
            closed = False
            try:
                await asyncio.wait_for(self._ws.close(), timeout=CLOSE_TIMEOUT_S)
                closed = True
            except TimeoutError:
                pass
            finally:
                if not closed and self._ws.transport is not None:
                    self._ws.transport.abort()
        if self._session is not None:
            await self._session.disconnect()

    async def _on_connected(self, ws: Any) -> None:
        self._ws = ws
        self._connected = True

    async def _on_disconnected(self, ws: Any) -> None:
        if not self._leaving:
            self.close_code = ws.close_code
        self.closed.set()

    async def _on_message(self, ws: Any, message: bytes | str) -> None:
        if self._leaving or self._callback_error is not None:
            return
        t = time.monotonic()
        try:
            frame = await self._serializer.deserialize(message)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                f"unreadable frame ({len(message)} bytes): {type(exc).__name__}"
            )
            return
        if frame is not None:
            try:
                self._on_frame(frame, t)
            except Exception as exc:  # noqa: BLE001
                self._callback_error = exc
                self.closed.set()

    def _check_open(self) -> WebsocketClientSession:
        if self._callback_error is not None:
            raise self._callback_error
        if self.closed.is_set() or self._session is None:
            raise CallClosed("connection is closed")
        return self._session

    async def _wait_for_slot(self) -> None:
        now = time.monotonic()
        # A pause longer than RESTART_AFTER_S restarts the clock so no burst follows.
        if self._next_due is None or now - self._next_due > RESTART_AFTER_S:
            due = now
        else:
            due = self._next_due
        # Advance from due time, not send time, so sleep errors do not accumulate.
        self._next_due = due + FRAME_SAMPLES / self._rate
        delay = due - now
        if delay > 0:
            await asyncio.sleep(delay)

    async def send_frame(self, pcm: bytes) -> float:
        """Wait for this frame's place on the real-time clock, send it, return the time it was sent.

        Raises ValueError unless pcm is exactly 512 samples, CallClosed if the connection is closed.
        """
        if len(pcm) != _FRAME_BYTES:
            raise ValueError(f"expected {_FRAME_BYTES} bytes, got {len(pcm)}")
        self._check_open()

        await self._wait_for_slot()

        session = self._check_open()

        payload = await self._serializer.serialize(
            OutputAudioRawFrame(pcm, self._rate, 1)
        )
        if payload is None or not await session.send(payload):
            raise CallClosed("connection is closed")
        return time.monotonic()
