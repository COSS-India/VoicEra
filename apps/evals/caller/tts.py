"""Speak scenario text lines with Sarvam TTS.

Reads the Sarvam API key from VoicEra provider auth (``EVAL_ORG_ID``) and sends
scenario turn text to Sarvam's TTS API.
"""

from __future__ import annotations

import io
import wave

import httpx
from pydantic import ValidationError

import apps.providers.cloud.sarvam.preview  # noqa: F401
from apps.evals.caller.place_call import CallSetup
from apps.evals.caller.scripted import Tts
from apps.evals.caller.services import ServiceFailed as SpeechFailed
from apps.evals.caller.services import read_api_key
from apps.evals.common.config import CallerSettings
from apps.evals.common.extcall_log import external_call
from apps.providers.cloud.sarvam.config import SarvamTTSConfig
from apps.providers.preview import PreviewProviderError, synthesize_preview
from apps.runtime.constants import websocket_sample_rate
from apps.runtime.services.backend import backend_client

_TIMEOUT_S = 30.0


def _build_config(key: str, settings: CallerSettings, lang: str) -> SarvamTTSConfig:
    try:
        return SarvamTTSConfig(
            api_key=key,
            model=settings.tts_model,
            voice=settings.tts_voice,
            # VoicEra's Sarvam catalog has no v4 entry, so nothing later turns "mr" into "mr-IN".
            language=lang if "-" in lang else f"{lang}-IN",
        )
    except ValidationError as exc:
        raise SpeechFailed(f"invalid Sarvam TTS config: {type(exc).__name__}") from None


def _preview_error(exc: PreviewProviderError) -> tuple[str, str]:
    cause = exc.__cause__
    if isinstance(cause, httpx.HTTPStatusError):
        code = str(cause.response.status_code)
        return code, f"Sarvam TTS failed: HTTP {code}"
    name = type(cause or exc).__name__
    return name, f"Sarvam TTS failed: {name}"


def _decode_wav(wav: bytes, rate: int) -> bytes:
    try:
        with wave.open(io.BytesIO(wav), "rb") as wf:
            ch, width, hz = wf.getnchannels(), wf.getsampwidth(), wf.getframerate()
            pcm = wf.readframes(wf.getnframes())
    except (wave.Error, EOFError, OSError) as exc:
        raise SpeechFailed(f"Sarvam TTS invalid WAV: {type(exc).__name__}") from None
    if (ch, width, hz) != (1, 2, rate):
        raise SpeechFailed(f"Sarvam TTS bad WAV: {width * 8}-bit {ch}ch at {hz} Hz")
    return pcm


async def _synthesize(
    cfg: SarvamTTSConfig, text: str, setup: CallSetup, run_id: str | None
) -> bytes:
    out = len(text.encode("utf-8"))
    async with (
        external_call(setup.store, run_id, "sarvam", "tts_text", bytes_out=out) as call,
        httpx.AsyncClient(timeout=_TIMEOUT_S, transport=setup.transport) as client,
    ):
        try:
            wav = await synthesize_preview("sarvam", cfg, text, client)
        except PreviewProviderError as exc:
            call.status, msg = _preview_error(exc)
            raise SpeechFailed(msg) from None
        call.bytes_in, call.status = len(wav), "200"
        return wav


async def open_tts(
    settings: CallerSettings, language: str, *, setup: CallSetup, run_id: str | None
) -> Tts:
    """Open a Sarvam TTS function for one scenario's language."""
    key = await read_api_key("sarvam", setup.backend or backend_client)
    cfg, rate = _build_config(key, settings, language), websocket_sample_rate()

    async def _speak(text: str) -> bytes:
        return _decode_wav(await _synthesize(cfg, text, setup, run_id), rate)

    return _speak
