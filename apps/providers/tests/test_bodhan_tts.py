"""WAV header peeling for Bodhan IndicSpeak-v2 streaming TTS."""

from __future__ import annotations

import asyncio
import struct
import wave
from contextlib import asynccontextmanager
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import numpy as np
import pytest
from pipecat.services.tts_service import TTSService

from apps.providers.adapters.bodhan.tts import BodhanTTSService, StreamingWavDecoder


def _pcm_wav(pcm: bytes, *, sample_rate: int = 24000, data_size: int | None = None) -> bytes:
    buffer = BytesIO()
    with wave.open(buffer, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm)
    raw = bytearray(buffer.getvalue())
    if data_size is not None:
        # Streaming WAV often advertises a dummy data-chunk size.
        raw[40:44] = struct.pack("<I", data_size)
        raw[4:8] = struct.pack("<I", 0xFFFFFFFF)
    return bytes(raw)


def test_decoder_strips_header_split_across_chunks():
    pcm = b"\x01\x00\x02\x00\x03\x00\x04\x00"
    wav = _pcm_wav(pcm)
    decoder = StreamingWavDecoder()

    first = decoder.feed(wav[:20])
    second = decoder.feed(wav[20:50])
    third = decoder.feed(wav[50:])
    tail = decoder.flush()

    assert first == b""
    assert decoder.header_complete is True
    assert decoder.sample_rate == 24000
    assert decoder.channels == 1
    assert decoder.bits_per_sample == 16
    assert first + second + third + tail == pcm


def test_decoder_accepts_streaming_dummy_sizes():
    pcm = b"\x10\x00\x20\x00"
    wav = _pcm_wav(pcm, data_size=0xFFFFFFFF)
    decoder = StreamingWavDecoder()
    out = decoder.feed(wav) + decoder.flush()
    assert decoder.header_complete is True
    assert out == pcm


def test_decoder_holds_odd_pcm_byte_until_flush():
    pcm = b"\x01\x00\x02"
    wav = _pcm_wav(pcm)
    decoder = StreamingWavDecoder()
    aligned = decoder.feed(wav)
    assert aligned == b"\x01\x00"
    assert decoder.flush() == b"\x02"


def test_decoder_rejects_non_wav():
    decoder = StreamingWavDecoder()
    with pytest.raises(ValueError, match="not a WAV"):
        decoder.feed(b'{"error":"nope"}!!!!')


@pytest.mark.parametrize("call_rate", [24000, 16000, 8000])
def test_slow_audio_reaches_the_call_whole(call_rate):
    """Pieces 0.25 s apart: nothing dropped and no clicks where they join."""
    t = np.arange(24000 * 2) / 24000
    speech = (8000 * np.sin(2 * np.pi * 180 * t)).astype("<i2").tobytes()
    wav = _pcm_wav(speech, data_size=0xFFFFFFFF)

    async def pieces(size):
        for start in range(0, len(wav), size):
            yield wav[start : start + size]
            await asyncio.sleep(0.25)

    @asynccontextmanager
    async def create(**_):
        yield SimpleNamespace(status_code=200, iter_bytes=pieces)

    async def run():
        service = BodhanTTSService(api_key="k")
        service._sample_rate, service._output_rate = 24000, call_rate
        service._client = SimpleNamespace(
            audio=SimpleNamespace(
                speech=SimpleNamespace(with_streaming_response=SimpleNamespace(create=create))
            )
        )
        return [frame async for frame in service.run_tts("नमस्ते", "ctx")]

    frames = asyncio.run(run())
    assert {frame.sample_rate for frame in frames} == {call_rate}
    heard = np.frombuffer(b"".join(frame.audio for frame in frames), "<i2").astype(float)
    assert abs(len(heard) - 2 * call_rate) <= 2

    # A click is a bend sharper than the tone itself can make (edges excluded).
    edge = call_rate // 20
    bend = np.abs(np.diff(heard[edge:-edge], 2)).max()
    assert bend <= 1.2 * 8000 * (2 * np.pi * 180 / call_rate) ** 2


def test_output_rate_comes_from_the_call():
    async def run():
        service = BodhanTTSService(api_key="k")
        with patch.object(TTSService, "setup", AsyncMock()):
            await service.setup(SimpleNamespace(audio_out_sample_rate=8000))
        return service._output_rate

    assert asyncio.run(run()) == 8000
