"""WAV header peeling for Bodhan IndicSpeak-v2 streaming TTS."""

from __future__ import annotations

import struct
import wave
from io import BytesIO

import pytest

from apps.providers.adapters.bodhan.tts import StreamingWavDecoder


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
