"""Transcribe agent speech PCM audio with Sarvam speech-to-text."""

from __future__ import annotations

import asyncio
import io
import wave
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

import numpy as np

from apps.evals.caller.place_call import CallSetup
from apps.evals.caller.services import Request, ServiceFailed, post, read_api_key
from apps.runtime.constants import websocket_sample_rate
from apps.runtime.services.backend import backend_client

if TYPE_CHECKING:
    from apps.evals.common.config import SimulatedCallerSettings

Stt = Callable[[bytes], Awaitable[str]]

_STT_URL = "https://api.sarvam.ai/speech-to-text"
_LABEL = "Sarvam speech-to-text"
_MAX_PIECE_S = 28
_SEARCH_TAIL_S = 5
_WINDOW_S = 0.1


def _encode_wav(pcm: bytes, rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(pcm)
    return buf.getvalue()


def _split_pcm(pcm: bytes, rate: int) -> list[bytes]:
    max_bytes = _MAX_PIECE_S * rate * 2
    if len(pcm) <= max_bytes:
        return [pcm]
    tail_offset = (_MAX_PIECE_S - _SEARCH_TAIL_S) * rate * 2
    win = max(1, round(_WINDOW_S * rate))
    pieces: list[bytes] = []
    pos = 0
    while len(pcm) - pos > max_bytes:
        tail_start = pos + tail_offset
        samples = np.frombuffer(
            pcm[tail_start : pos + max_bytes], dtype=np.int16
        ).astype(np.float64)
        cs = np.concatenate(([0.0], np.cumsum(samples * samples)))
        best = int(np.argmin(cs[win:] - cs[:-win]))
        cut = tail_start + (best + win // 2) * 2
        pieces.append(pcm[pos:cut])
        pos = cut
    pieces.append(pcm[pos:])
    return pieces


async def open_stt(
    settings: SimulatedCallerSettings,
    language: str,
    *,
    setup: CallSetup,
    run_id: str | None,
) -> Stt:
    """Open a Sarvam STT function for one scenario's language."""
    key = await read_api_key("sarvam", setup.backend or backend_client)
    lang = language if "-" in language else f"{language}-IN"
    rate = websocket_sample_rate()
    fields = {"model": settings.stt_model, "language_code": lang, "mode": "transcribe"}
    headers = {"api-subscription-key": key}

    async def _transcribe_piece(piece: bytes) -> str:
        wav = _encode_wav(piece, rate)
        req = Request(
            service="sarvam",
            data_type="bot_audio",
            label=_LABEL,
            url=_STT_URL,
            headers=headers,
            bytes_out=len(wav),
            body={"data": fields, "files": {"file": ("audio.wav", wav, "audio/wav")}},
        )
        data = await post(setup, run_id, req)
        transcript = data.get("transcript")
        if not isinstance(transcript, str):
            raise ServiceFailed(f"{_LABEL} failed: missing transcript")
        return transcript.strip()

    async def _transcribe(pcm: bytes) -> str:
        if not pcm:
            return ""
        parts = await asyncio.gather(
            *(_transcribe_piece(piece) for piece in _split_pcm(pcm, rate))
        )
        return " ".join(part for part in parts if part)

    return _transcribe
