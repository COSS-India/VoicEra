"""Bodhan STT: caller audio leaves in 160 ms pieces, and a commit never loses the tail.

Pipecat's OpenAI Realtime client sends ~70 ms appends (its resampler groups the
20 ms frames), each a base64 encode, JSON message and TLS record: ~7,000 messages
a second at 500 calls. BodhanSTTService sends 160 ms pieces instead
(BODHAN_SEND_CHUNK_MS, 0 = off).
"""

from __future__ import annotations

import asyncio
import base64

from apps.providers.adapters.bodhan import stt as bodhan_stt

FRAME_20MS = b"\x01\x00" * 320  # 20 ms of 16 kHz 16-bit mono


def _service(monkeypatch):
    svc = bodhan_stt.BodhanSTTService(api_key="test-key", language="hi")
    svc._sample_rate = 16000
    svc._session_ready = True  # tests below the session handshake start configured
    sent: list[dict] = []

    async def capture(message: dict):
        sent.append(message)

    # Below BodhanSTTService._ws_send: lookahead injection still runs, nothing hits the network.
    monkeypatch.setattr(
        bodhan_stt.OpenAIRealtimeSTTService, "_ws_send", lambda self, m: capture(m)
    )
    return svc, sent


def _appends(sent: list[dict]) -> list[int]:
    """Bytes of 24 kHz audio in each append, in order."""
    return [
        len(base64.b64decode(m["audio"]))
        for m in sent
        if m["type"] == "input_audio_buffer.append"
    ]


def test_audio_goes_out_in_160ms_pieces(monkeypatch):
    async def run():
        svc, sent = _service(monkeypatch)
        for _ in range(17):  # 340 ms
            await svc._send_audio(FRAME_20MS)
        assert len(_appends(sent)) == 2  # two 160 ms pieces; 20 ms still buffered
        assert len(svc._tx_buf) == len(FRAME_20MS)

    asyncio.run(run())


def test_commit_sends_the_tail_first(monkeypatch):
    async def run():
        svc, sent = _service(monkeypatch)
        for _ in range(16):  # two whole pieces; also warms up the resampler
            await svc._send_audio(FRAME_20MS)
        sent.clear()
        for _ in range(3):  # a 60 ms tail, still buffered
            await svc._send_audio(FRAME_20MS)
        assert sent == []
        await svc._commit_audio_buffer()
        kinds = [m["type"] for m in sent]
        assert kinds == ["input_audio_buffer.append", "input_audio_buffer.commit"]
        assert not svc._tx_buf

    asyncio.run(run())


async def _delivered(monkeypatch, chunk_ms: int, frames: int) -> tuple[int, int]:
    """(bytes of 24 kHz audio sent, append messages) for ``frames`` frames + a commit."""
    monkeypatch.setattr(bodhan_stt, "SEND_CHUNK_MS", chunk_ms)
    svc, sent = _service(monkeypatch)
    for _ in range(frames):
        await svc._send_audio(FRAME_20MS)
    await svc._commit_audio_buffer()
    return sum(_appends(sent)), len(_appends(sent))


def test_same_audio_as_frame_by_frame(monkeypatch):
    """Batching changes how many messages carry the audio, not the audio itself.

    Pipecat's stream resampler holds back ~47 ms either way; batching must not
    lose more than that.
    """

    async def run():
        unbatched, msgs_unbatched = await _delivered(monkeypatch, 0, 53)  # 1.06 s
        batched, msgs_batched = await _delivered(monkeypatch, 160, 53)
        assert abs(batched - unbatched) <= 24000 * 2 * 10 // 1000  # within 10 ms
        # The resampler already groups frames into ~70 ms appends; 160 ms halves that again.
        assert msgs_batched * 2 <= msgs_unbatched

    asyncio.run(run())


def test_clear_drops_buffered_audio(monkeypatch):
    async def run():
        svc, sent = _service(monkeypatch)
        await svc._send_audio(FRAME_20MS)
        await svc._clear_audio_buffer()
        assert not svc._tx_buf
        assert [m["type"] for m in sent] == ["input_audio_buffer.clear"]

    asyncio.run(run())


def test_no_audio_before_the_session_is_configured(monkeypatch):
    """Bodhan drops the connection if audio arrives before session.update."""

    async def run():
        svc, sent = _service(monkeypatch)
        svc._session_ready = False
        for _ in range(20):  # 400 ms while the session is being set up
            await svc._send_audio(FRAME_20MS)
        await svc._commit_audio_buffer()
        assert sent == []  # no append and no commit yet
        monkeypatch.setattr(
            bodhan_stt.OpenAIRealtimeSTTService,
            "_handle_session_updated",
            lambda self, evt: _ready(self),
        )
        await svc._handle_session_updated({"type": "session.updated"})
        assert [m["type"] for m in sent] == [
            "input_audio_buffer.append"
        ]  # held audio goes first
        assert not svc._tx_buf

    async def _ready(self):
        self._session_ready = True

    asyncio.run(run())


def test_audio_held_before_the_session_is_capped(monkeypatch):
    async def run():
        svc, _ = _service(monkeypatch)
        svc._session_ready = False
        for _ in range(250):  # 5 s, more than the 2 s kept
            await svc._send_audio(FRAME_20MS)
        assert len(svc._tx_buf) == bodhan_stt.MAX_PRE_SESSION_MS * 16000 // 1000 * 2

    asyncio.run(run())
