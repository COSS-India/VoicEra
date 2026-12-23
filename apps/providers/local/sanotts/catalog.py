"""sanoTTS model catalog (model-server ``tts/sanotts`` slot).

CPU-only NumPy inference via [ampixa/sanoTTS](https://huggingface.co/ampixa/sanoTTS).
Each voice belongs to one language; the per-language dropdown lists every
packaged voice for that language. ``language`` is sent on every request so the
server can pick a default voice when the agent does not name one.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

SAMPLE_RATE = 24000

GATEWAY_MODEL_ID = "sanotts"
TTS_MODEL = "sanotts"

_ROSTER_PATH = Path(__file__).with_name("_roster.json")
_ROSTER = json.loads(_ROSTER_PATH.read_text(encoding="utf-8"))
_VOICE_ROWS: list[dict] = _ROSTER["voices"]
_DEFAULT_BY_LANG: dict[str, str] = _ROSTER["default_voice"]

TTS_VOICES: tuple[str, ...] = tuple(sorted({r["id"] for r in _VOICE_ROWS}))
DEFAULT_TTS_VOICE = _DEFAULT_BY_LANG.get("en", "heart-nano")

_TTS_LANGS: dict[str, str] = {lang: lang for lang in sorted(_DEFAULT_BY_LANG)}


def voices_for(lang: str) -> list[str]:
    lang = lang.lower()
    return [r["id"] for r in _VOICE_ROWS if r["language"] == lang]


def _tts_settings() -> dict[str, dict]:
    settings: dict[str, dict] = {}
    for vendor in _TTS_LANGS:
        options = voices_for(vendor)
        settings[vendor] = {
            "voice": {
                "default": _DEFAULT_BY_LANG.get(vendor, options[0]),
                "options": options,
                "input_type": "dropdown",
                "description": "sanoTTS voice id for this language.",
            },
        }
    return settings


TTS_CAPABILITIES: dict[str, dict] = {
    TTS_MODEL: {
        "languages": dict(_TTS_LANGS),
        "settings": _tts_settings(),
    },
}


def resolve_wire_language(canonical: str) -> str:
    code = (canonical or "").strip().lower()
    if code in _TTS_LANGS:
        return code
    return code


def resolve_base_url() -> str:
    url = (os.getenv("MODEL_SERVER_URL") or "").strip()
    if not url:
        raise RuntimeError("MODEL_SERVER_URL is required (set it in docker-compose)")
    return url