"""Deployment configuration for the sanotts CPU slot."""
from __future__ import annotations

import os
from dataclasses import dataclass


def _text(raw: str | None, default: str) -> str:
    return default if raw is None or not raw.strip() else raw.strip()


def _int(raw: str | None, default: int) -> int:
    if raw is None or not raw.strip():
        return default
    return int(raw.strip())


@dataclass(frozen=True)
class Config:
    host: str
    model_name: str
    cache_dir: str
    default_voice: str
    threads: int
    log_level: str
    hf_home: str

    @classmethod
    def from_env(cls) -> "Config":
        return cls(
            host=_text(os.getenv("SANOTTS_HOST"), "0.0.0.0"),
            model_name=_text(os.getenv("SANOTTS_MODEL_NAME"), "sanotts"),
            cache_dir=_text(
                os.getenv("SANOTTS_CACHE_DIR"), "/root/.cache/huggingface/sanotts"
            ),
            default_voice=_text(os.getenv("SANOTTS_DEFAULT_VOICE"), "heart-nano"),
            threads=max(1, _int(os.getenv("SANOTTS_THREADS"), 1)),
            log_level=_text(os.getenv("SANOTTS_LOG_LEVEL"), "INFO"),
            hf_home=_text(os.getenv("HF_HOME"), "/root/.cache/huggingface"),
        )