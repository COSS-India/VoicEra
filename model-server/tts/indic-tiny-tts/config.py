"""Deployment configuration for the Indic Tiny TTS CPU slot."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _text(raw: str | None, default: str) -> str:
    return default if raw is None or not raw.strip() else raw.strip()


def _int(raw: str | None, default: int) -> int:
    if raw is None or not raw.strip():
        return default
    return int(raw.strip())


_DEFAULT_MODEL_DIR = str(Path(__file__).resolve().parent / "models" / "tamil")


@dataclass(frozen=True)
class Config:
    host: str
    model_name: str
    model_dir: str
    default_voice: str
    threads: int
    log_level: str
    hf_home: str

    @classmethod
    def from_env(cls) -> "Config":
        return cls(
            host=_text(os.getenv("INDIC_TINY_TTS_HOST"), "0.0.0.0"),
            model_name=_text(os.getenv("INDIC_TINY_TTS_MODEL_NAME"), "indic-tiny-tts"),
            model_dir=_text(os.getenv("INDIC_TINY_TTS_MODEL_DIR"), _DEFAULT_MODEL_DIR),
            default_voice=_text(os.getenv("INDIC_TINY_TTS_DEFAULT_VOICE"), "female"),
            threads=max(1, _int(os.getenv("INDIC_TINY_TTS_THREADS"), 1)),
            log_level=_text(os.getenv("INDIC_TINY_TTS_LOG_LEVEL"), "INFO"),
            hf_home=_text(os.getenv("HF_HOME"), "/root/.cache/huggingface"),
        )
