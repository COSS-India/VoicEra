"""Bodhan hosted STT + TTS catalog (early-access IndicSpeak-v2 and Indic-Transcribe Realtime)."""

from __future__ import annotations

import json
import os

from ...capabilities import expand_settings

# Overridable so load tests can point the runtime at a stand-in
# (model-server/tests/mock_models.py) instead of the billed API.
API_BASE_URL = os.getenv("BODHAN_API_BASE_URL", "https://api.bodhan.ai/v1").rstrip("/")
TTS_ENDPOINT = f"{API_BASE_URL}/audio/speech"
REALTIME_BASE_URL = os.getenv("BODHAN_REALTIME_URL", "wss://api.bodhan.ai/v1/realtime")

STT_MODEL = "indic-transcribe-realtime"
TTS_MODEL = "IndicSpeak-v2"

DEFAULT_STT_LANGUAGE = "hi"
DEFAULT_LOOKAHEAD_MS = 320
LOOKAHEAD_MS_OPTIONS: tuple[int, ...] = (80, 160, 320, 640, 1280, 1920, 3840)

DEFAULT_TTS_VOICE = "amit"
DEFAULT_TTS_STYLE = "default"
DEFAULT_TTS_PACE = "moderate"
SAMPLE_RATE = 24000

TTS_PACES: tuple[str, ...] = (
    "very slow",
    "slow",
    "moderate",
    "fast",
    "very fast",
)

TTS_STYLES: tuple[str, ...] = (
    "calm explainer",
    "energetic enthusiast",
    "reflective mentor",
    "relatable peer",
    "socratic challenger",
    "storyteller",
    "strict disciplinarian",
    "warm encourager",
    "customer care",
    "children's books",
    "e-learning",
    "audiobook",
    "documentary",
    "news",
    "sales",
    "debt collection",
    "child speaking",
    "advertisement",
    "sports commentary",
    "drama",
    "default",
    "projected",
    "sympathetic",
    "laughing",
    "sarcastic",
    "calm",
    "whisper",
    "enunciated",
    "talking to a pet",
    "confused",
    "animal",
    "sleepy",
    "awe",
    "talking to a child",
    "narration",
    "nonverbal",
    "bored",
    "desire",
)

# Vendor language code → VoicEra canonical id. Bodhan codes already match.
_STT_LANGS: dict[str, str] = {
    "as": "as",
    "bgc": "bgc",
    "bhb": "bhb",
    "bho": "bho",
    "bn": "bn",
    "brx": "brx",
    "doi": "doi",
    "en": "en",
    "gu": "gu",
    "hi": "hi",
    "hne": "hne",
    "kn": "kn",
    "kok": "kok",
    "ks": "ks",
    "mai": "mai",
    "ml": "ml",
    "mni": "mni",
    "mr": "mr",
    "ne": "ne",
    "or": "or",
    "pa": "pa",
    "sa": "sa",
    "sat": "sat",
    "sd": "sd",
    "ta": "ta",
    "te": "te",
    "ur": "ur",
}

# IndicSpeak-v2 roster from the early-access guide. Voices are per language.
TTS_SPEAKERS: dict[str, tuple[str, ...]] = {
    "as": ("ankur", "prastuti"),
    "bn": ("ishita", "sourav"),
    "brx": ("gwrbw", "sansuma"),
    "doi": ("preeti", "sham"),
    "en": (
        "s_014199",
        "s_018485",
        "s_019565",
        "s_001221",
        "s_003866",
        "s_009074",
        "s_013546",
        "s_016039",
        "s_018508",
        "s_023540",
    ),
    "gu": ("dhara", "parth"),
    "hi": ("amit", "kavya"),
    "kn": ("adarsh", "deepika"),
    "ks": ("ishfaq", "zoon"),
    "kok": ("anjali", "sandeep"),
    "mai": ("madhukar", "vaidehi"),
    "ml": ("kiran", "lakshmi"),
    "mni": ("chaoba", "thoibi"),
    "mr": ("anagha", "chinmay"),
    "ne": ("sagar", "srijana"),
    "or": ("akash", "itishree"),
    "pa": ("kaur", "manpreet"),
    "sa": ("aryaman", "bharati"),
    "sat": ("phulmani", "sibu"),
    "sd": ("moomal", "rano"),
    "ta": ("anitha", "arun"),
    "te": ("sravani", "vamsi"),
    "ur": ("saba", "zaid"),
}

_TTS_LANGS: dict[str, str] = {code: code for code in TTS_SPEAKERS}


def _lookahead_meta() -> dict:
    return {
        "default": DEFAULT_LOOKAHEAD_MS,
        "options": list(LOOKAHEAD_MS_OPTIONS),
        "input_type": "dropdown",
        "description": (
            "Milliseconds the model waits after each word before committing. "
            "Shorter is faster; longer is more accurate. Live default is 320."
        ),
    }


def _style_meta() -> dict:
    return {
        "default": DEFAULT_TTS_STYLE,
        "options": list(TTS_STYLES),
        "input_type": "dropdown",
        "description": "Speaking style sent inside IndicSpeak-v2 instructions JSON.",
    }


def _pace_meta() -> dict:
    return {
        "default": DEFAULT_TTS_PACE,
        "options": list(TTS_PACES),
        "input_type": "dropdown",
        "description": "Speaking pace sent inside IndicSpeak-v2 instructions JSON.",
    }


def _tts_settings() -> dict[str, dict]:
    settings: dict[str, dict] = {}
    for vendor, speakers in TTS_SPEAKERS.items():
        default_voice = (
            DEFAULT_TTS_VOICE if DEFAULT_TTS_VOICE in speakers else speakers[0]
        )
        settings[vendor] = {
            "voice": {
                "default": default_voice,
                "options": list(speakers),
                "input_type": "dropdown",
                "description": "IndicSpeak-v2 voice for this language.",
            },
            "style": _style_meta(),
            "pace": _pace_meta(),
        }
    return settings


STT_CAPABILITIES: dict[str, dict] = {
    STT_MODEL: {
        "languages": dict(_STT_LANGS),
        "settings": expand_settings(_STT_LANGS, {"lookahead_ms": _lookahead_meta()}),
    },
}

TTS_CAPABILITIES: dict[str, dict] = {
    TTS_MODEL: {
        "languages": dict(_TTS_LANGS),
        "settings": _tts_settings(),
    },
}


def resolve_wire_language(model: str, canonical: str, *, kind: str = "stt") -> str:
    """Map canonical language id to the Bodhan wire code for the given model."""
    caps = STT_CAPABILITIES if kind == "stt" else TTS_CAPABILITIES
    entry = caps.get(model)
    if not entry:
        return canonical
    for vendor_code, canon in entry["languages"].items():
        if canon == canonical:
            return vendor_code
    return canonical


def speech_instructions(
    *,
    language: str,
    style: str | None = None,
    pace: str | None = None,
) -> str:
    """Serialize IndicSpeak-v2 ``instructions`` as a JSON object string."""
    payload: dict[str, str] = {"language": language}
    if style:
        payload["style"] = style
    if pace:
        payload["pace"] = pace
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False)


def speech_payload(
    *,
    text: str,
    model: str,
    voice: str,
    language: str,
    style: str | None = None,
    pace: str | None = None,
) -> dict[str, str]:
    """OpenAI-shaped ``POST /v1/audio/speech`` body for IndicSpeak-v2."""
    return {
        "model": model,
        "input": text,
        "voice": voice,
        "instructions": speech_instructions(language=language, style=style, pace=pace),
    }


def realtime_connect_url(model: str = STT_MODEL) -> str:
    """WebSocket URL with the model query Bodhan requires plus OpenAI intent."""
    return f"{REALTIME_BASE_URL}?model={model}&intent=transcription"
