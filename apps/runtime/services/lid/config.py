"""Environment-backed settings for the Anuvani-LID client."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class AnuvaniLidSettings:
    url: str
    min_seconds: float = 1.0
    min_score: float = 0.4
    timeout_seconds: float = 5.0


def _env_float(name: str, default: float) -> float:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def load_anuvani_lid_settings() -> AnuvaniLidSettings | None:
    """Return settings when ``ANUVANI_LID_URL`` is set; otherwise ``None`` (disabled)."""
    url = (os.getenv("ANUVANI_LID_URL") or "").strip().rstrip("/")
    if not url:
        return None
    return AnuvaniLidSettings(
        url=url,
        min_seconds=max(0.5, _env_float("ANUVANI_LID_MIN_SECONDS", 1.0)),
        min_score=min(1.0, max(0.0, _env_float("ANUVANI_LID_MIN_SCORE", 0.4))),
        timeout_seconds=max(1.0, _env_float("ANUVANI_LID_TIMEOUT_SECONDS", 5.0)),
    )


def anuvani_lid_enabled() -> bool:
    return load_anuvani_lid_settings() is not None
