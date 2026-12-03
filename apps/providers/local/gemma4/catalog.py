"""Gemma 4 26B A4B model catalog (model-server ``llm/gemma-4-26b-a4b`` slot).

The slot is vLLM, which serves OpenAI ``/v1/chat/completions``; the gateway
forwards it unchanged. So there is no wire client here, only Pipecat's
OpenAI-compatible LLM service pointed at the model-server.

The model id is the slot id. vLLM rejects any request whose ``model`` field is
not the name it was started with (``SERVED_NAME`` in the slot's Dockerfile), and
it does so at call time with a 400, so the two must stay equal.
"""

from __future__ import annotations

import os

# Slot id from model-server GET /v1/models -- the folder under model-server/llm/.
GATEWAY_MODEL_ID = "gemma-4-26b-a4b"

LLM_MODELS: tuple[str, ...] = (GATEWAY_MODEL_ID,)
DEFAULT_LLM_MODEL = GATEWAY_MODEL_ID

# vLLM checks no key, but Pipecat's OpenAI client will not start without one.
PLACEHOLDER_API_KEY = "not-needed"


def resolve_base_url() -> str:
    """OpenAI base URL (must include /v1) — required via Compose ``MODEL_SERVER_URL``."""
    url = (os.getenv("MODEL_SERVER_URL") or "").strip()
    if not url:
        raise RuntimeError("MODEL_SERVER_URL is required (set it in docker-compose)")
    return url
