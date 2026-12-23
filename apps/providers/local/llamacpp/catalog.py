"""llama.cpp LLM catalog (OpenAI-compatible ``/v1/chat/completions``)."""

from __future__ import annotations

import os

DEFAULT_LLM_MODEL = "qwen2.5-1.5b-instruct"

# Common ids when served with ``--alias`` matching the GGUF name.
LLM_MODELS: tuple[str, ...] = (
    DEFAULT_LLM_MODEL,
    "qwen2.5-1.5b-instruct-q4_k_m",
    "qwen3-0.6b",
)


def resolve_base_url(override: str | None = None) -> str:
    raw = (override or os.getenv("LLAMACPP_BASE_URL") or "").strip()
    if not raw:
        raw = "http://host.docker.internal:8080/v1"
    return raw.rstrip("/")