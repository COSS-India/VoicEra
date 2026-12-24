"""Indic Nemotron STT client: audio leaves in 160 ms pieces, and flush_eos never blocks the call.

Under load, sending every 20 ms Pipecat frame as its own websocket message flooded
the STT server's message loop (finals seconds late, turns lost from ~20 calls),
and waiting for each final inside process_frame backed the call's audio up behind
one slow final. These tests pin the fix and its two switches back to the old
behaviour (NEMOTRON_SEND_CHUNK_MS=0, NEMOTRON_FLUSH_BLOCKING=1).
"""

from __future__ import annotations

import asyncio
import json

from apps.providers.local.indic_nemotron import stt as nem

FRAME_20MS = b"\x01\x00" * 320  # 20 ms of 16 kHz 16-bit mono
PIECE_160MS = 16000 * 160 // 1000 * 2  # 5120 bytes


class _FakeSocket:
    def __init__(self) -> None:
        self.sent: list = []
        self.incoming: asyncio.Queue = asyncio.Queue()

    async def send(self, data) -> None:
        self.sent.append(data)

    def __aiter__(self):
        return self

    async def __anext__(self):
        item = await self.incoming.get()
        if item is None:
            raise StopAsyncIteration
        return item

    async def close(self) -> None:
        await self.incoming.put(None)


def _service(monkeypatch):
    svc = nem.IndicNemotronSTTService(
        ws_url="ws://stt/v1/asr/ws", language="en", sample_rate=16000
    )
    pushed: list = []

    async def push_frame(frame, *args, **kwargs):
        pushed.append(frame)

    async def noop(*args, **kwargs):
        return None

    monkeypatch.setattr(svc, "push_frame", push_frame)
    for name in (
        "start_ttfb_metrics",
        "stop_ttfb_metrics",
        "start_processing_metrics",
        "stop_processing_metrics",
    ):
        monkeypatch.setattr(svc, name, noop)
    ws = _FakeSocket()
    svc._websocket = ws
    return svc, ws, pushed


def _audio_sizes(ws: _FakeSocket) -> list[int]:
    return [len(m) for m in ws.sent if isinstance(m, (bytes, bytearray))]


def test_audio_is_sent_in_160ms_pieces(monkeypatch):
    async def run():
        svc, ws, _ = _service(monkeypatch)
        for _ in range(17):  # 340 ms of audio
            await svc._send_buffered(FRAME_20MS)
        assert _audio_sizes(ws) == [PIECE_160MS, PIECE_160MS]
        assert len(svc._tx_buf) == len(FRAME_20MS)  # 20 ms waits for the next piece

    asyncio.run(run())


def test_flush_sends_the_tail_then_flush_eos_without_waiting(monkeypatch):
    monkeypatch.setattr(nem, "FLUSH_BLOCKING", False)

    async def run():
        svc, ws, _ = _service(monkeypatch)
        for _ in range(3):
            await svc._send_buffered(FRAME_20MS)
        loop = asyncio.get_running_loop()
        started = loop.time()
        await svc._flush_utterance()
        assert (
            loop.time() - started < 0.1
        )  # no final arrived, and nothing waited for it
        assert _audio_sizes(ws)[-1] == 3 * len(FRAME_20MS)
        assert json.loads(ws.sent[-1]) == {"action": "flush_eos"}
        await svc._disconnect()

    asyncio.run(run())


def test_each_flush_gets_its_own_final_in_order(monkeypatch):
    monkeypatch.setattr(nem, "FLUSH_BLOCKING", False)

    async def run():
        svc, ws, pushed = _service(monkeypatch)
        svc._receiver_task = asyncio.create_task(svc._receive_handler())
        await svc._send_buffered(FRAME_20MS)
        await svc._flush_utterance()
        await svc._send_buffered(FRAME_20MS)
        await svc._flush_utterance()  # before the first final: must not be skipped
        assert sum(1 for m in ws.sent if isinstance(m, str) and "flush_eos" in m) == 2
        await ws.incoming.put(json.dumps({"text": "one", "is_final": True}))
        await ws.incoming.put(json.dumps({"text": "two", "is_final": True}))
        await asyncio.sleep(0.05)
        assert not svc._flush_waits
        assert [f.text for f in pushed if type(f).__name__ == "TranscriptionFrame"] == [
            "one",
            "two",
        ]
        await svc._disconnect()

    asyncio.run(run())


def test_blocking_mode_still_waits_for_the_final(monkeypatch):
    monkeypatch.setattr(nem, "FLUSH_BLOCKING", True)

    async def run():
        svc, ws, _ = _service(monkeypatch)
        svc._receiver_task = asyncio.create_task(svc._receive_handler())

        async def answer_later():
            await asyncio.sleep(0.2)
            await ws.incoming.put(json.dumps({"text": "x", "is_final": True}))

        asyncio.create_task(answer_later())
        loop = asyncio.get_running_loop()
        started = loop.time()
        await svc._flush_utterance()
        assert 0.15 < loop.time() - started < 1.0
        await svc._disconnect()

    asyncio.run(run())


def test_chunking_off_sends_every_frame(monkeypatch):
    async def run():
        svc, ws, _ = _service(monkeypatch)
        svc._tx_chunk = 0  # NEMOTRON_SEND_CHUNK_MS=0
        await svc._send_buffered(FRAME_20MS)
        await svc._send_buffered(FRAME_20MS)
        assert _audio_sizes(ws) == [len(FRAME_20MS), len(FRAME_20MS)]

    asyncio.run(run())


def test_disconnect_releases_waiting_flushes(monkeypatch):
    monkeypatch.setattr(nem, "FLUSH_BLOCKING", False)

    async def run():
        svc, _ws, _ = _service(monkeypatch)
        await svc._flush_utterance()
        event = svc._flush_waits[0][0]
        await svc._disconnect()
        assert event.is_set() and not svc._flush_waits and not svc._flush_tasks

    asyncio.run(run())


class _ClosingSocket(_FakeSocket):
    """Fails the first send the way Nemotron's idle reaper leaves a stream."""

    async def send(self, data) -> None:
        import websockets

        raise websockets.exceptions.ConnectionClosedOK(None, None)


def test_reaped_stream_reconnects_and_resends(monkeypatch):
    async def run():
        svc, _, _ = _service(monkeypatch)
        svc._websocket = _ClosingSocket()
        fresh = _FakeSocket()

        async def connect():
            svc._websocket = fresh

        monkeypatch.setattr(svc, "_connect", connect)
        audio = FRAME_20MS * 8  # one whole 160 ms piece
        frames = [f async for f in svc.run_stt(audio)]
        assert not [f for f in frames if type(f).__name__ == "ErrorFrame"]
        assert _audio_sizes(fresh) == [
            PIECE_160MS
        ]  # the piece the closed socket refused
        assert not svc._tx_buf

    asyncio.run(run())
