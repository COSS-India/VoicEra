"""Indic Tiny TTS catalog (model-server ``tts/indic-tiny-tts`` slot).

CPU ONNX Tamil TTS from sulabhkatiyar/indic-tiny-tts-tamil. Two voices:
``female`` and ``male``. ``language`` is sent on every request.
"""
from __future__ import annotations

import os

SAMPLE_RATE = 24000

GATEWAY_MODEL_ID = "indic-tiny-tts"
TTS_MODEL = "indic-tiny-tts"

TTS_VOICES: tuple[str, ...] = ("female", "male")
DEFAULT_TTS_VOICE = "female"

_TTS_LANGS: dict[str, str] = {"ta": "ta"}


def voices_for(lang: str) -> list[str]:
    if lang.lower() in _TTS_LANGS or lang.lower() == "ta-in":
        return list(TTS_VOICES)
    return []


def _tts_settings() -> dict[str, dict]:
    return {
        "ta": {
            "voice": {
                "default": DEFAULT_TTS_VOICE,
                "options": list(TTS_VOICES),
                "input_type": "dropdown",
                "description": "Indic Tiny TTS Tamil voice.",
            },
        },
    }


TTS_CAPABILITIES: dict[str, dict] = {
    TTS_MODEL: {
        "languages": dict(_TTS_LANGS),
        "settings": _tts_settings(),
    },
}


def resolve_wire_language(canonical: str) -> str:
    code = (canonical or "").strip().lower()
    if code in {"ta", "ta-in"}:
        return "ta"
    return code


def resolve_base_url() -> str:
    url = (os.getenv("MODEL_SERVER_URL") or "").strip()
    if not url:
        raise RuntimeError("MODEL_SERVER_URL is required (set it in docker-compose)")
    return url
