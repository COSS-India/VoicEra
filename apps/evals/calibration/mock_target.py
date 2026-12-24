"""Mock VoicEra WebSocket target speaking Pipecat protobuf frames."""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Self

from google.protobuf.message import DecodeError
from pipecat.frames.frames import Frame, InputAudioRawFrame
from pipecat.serializers.protobuf import ProtobufFrameSerializer
from websockets.asyncio.server import Server, ServerConnection, serve


@dataclass(frozen=True)
class ReceivedAudio:
    """One audio frame received from a caller."""

    t: float  # time.monotonic() when it arrived
    pcm: bytes
    rate: int


@dataclass
class MockCall:
    """One WebSocket connection handled by MockTarget."""

    path: str  # request path with the query string
    audio: list[ReceivedAudio] = field(default_factory=list)


async def _read_audio(
    serializer: ProtobufFrameSerializer, raw: bytes | str
) -> InputAudioRawFrame | None:
    if not isinstance(raw, bytes):
        return None
    try:
        frame = await serializer.deserialize(raw)
    except (DecodeError, TypeError, ValueError):
        return None
    return frame if isinstance(frame, InputAudioRawFrame) else None


class MockTarget:
    """Async context manager; listens on 127.0.0.1 on a free port.

    on_connect: sent in order as soon as a call connects; a Frame is serialized,
        bytes go out unchanged.
    hang_up_after: close with code 1000 after that many audio frames.
    """

    def __init__(
        self,
        *,
        on_connect: Sequence[Frame | bytes] = (),
        hang_up_after: int | None = None,
    ) -> None:
        self._on_connect = tuple(on_connect)
        self._hang_up_after = hang_up_after
        self.calls: list[MockCall] = []
        self._server: Server | None = None
        self._port: int | None = None

    def url(self, path: str = "/agent/org/agent?call_id=c1") -> str:
        """WebSocket URL for this target at ``path``."""
        if self._port is None:
            raise RuntimeError("MockTarget is not running")
        return f"ws://127.0.0.1:{self._port}{path}"

    async def _greet(
        self, ws: ServerConnection, serializer: ProtobufFrameSerializer
    ) -> None:
        for item in self._on_connect:
            payload = (
                item if isinstance(item, bytes) else await serializer.serialize(item)
            )
            if payload is not None:
                await ws.send(payload)

    async def _handle(self, ws: ServerConnection) -> None:
        path = ws.request.path if ws.request is not None else ""
        call = MockCall(path=path)
        self.calls.append(call)
        serializer = ProtobufFrameSerializer()
        await self._greet(ws, serializer)
        async for raw in ws:
            t = time.monotonic()
            frame = await _read_audio(serializer, raw)
            if frame is None:
                continue
            call.audio.append(
                ReceivedAudio(t=t, pcm=frame.audio, rate=frame.sample_rate)
            )
            if (
                self._hang_up_after is not None
                and len(call.audio) >= self._hang_up_after
            ):
                await ws.close(1000)
                return

    async def __aenter__(self) -> Self:
        self._server = await serve(self._handle, "127.0.0.1", 0)
        self._port = self._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *exc: object) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
            self._port = None
