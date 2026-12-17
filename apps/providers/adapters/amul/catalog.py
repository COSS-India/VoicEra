"""Amul dev voice LLM catalog."""

from __future__ import annotations

DEFAULT_URL = "https://voice.dev.amulai.in"
VOICE_PATH = "/api/voice/"

DEFAULT_LLM_MODEL = (
    "amul-dev (Hindi, Marathi, Gujarati, English, Kannada, Telugu)"
)
LLM_MODELS: tuple[str, ...] = (DEFAULT_LLM_MODEL,)

# Reply markers ``<lang:CODE>``. These are already VoicEra canonical ids.
VOICE_LANG_CODES: tuple[str, ...] = ("en", "gu", "hi", "mr", "bn", "pa", "kn", "te")

# Fixed for the shared dev eval farmer. Not an agent-config field.
DEFAULT_USER_ID = "5550000001"


def resolve_base_url(override: str | None = None) -> str:
    if override:
        return override.rstrip("/")
    return DEFAULT_URL.rstrip("/")
