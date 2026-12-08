"""Sandbox platform calls: spoken fallback when the agent cannot run (BE-8).

If the agent pipeline fails on a platform call, the caller would otherwise
hear silence until the 3-minute cap. Instead the provider's own TTS says a
short apology (it does not depend on the agent's TTS, which may be what
failed) and the call is hung up.
"""

from __future__ import annotations

import asyncio

from loguru import logger

from apps.runtime.constants import sandbox_fallback_message
from apps.runtime.services.backend import backend_client
from apps.telephony.registry import build_config, create_client

# Rough speaking rate for Plivo's TTS, used to wait before hanging up.
_WORDS_PER_SECOND = 2.5
_MAX_WAIT_SECONDS = 12.0


def _speech_seconds(text: str) -> float:
    return min(_MAX_WAIT_SECONDS, len(text.split()) / _WORDS_PER_SECOND + 1.0)


async def play_fallback_and_hangup(
    org_id: str, provider: str, provider_call_sid: str
) -> None:
    """Best effort: never raises. Must run while the media stream is still
    open — with ``keepCallAlive`` the call drops as soon as it closes."""
    sid = str(provider_call_sid or "").strip()
    if not sid or sid == "unknown":
        return
    try:
        auth = await backend_client.get_provider_auth(provider, org_id)
        config = build_config(
            provider,
            **{k: v for k, v in auth.items() if v is not None and str(v).strip()},
        )
        client = create_client(config)
        speak = getattr(client, "speak_on_call", None)
        hangup = getattr(client, "hangup_call", None)
        text = sandbox_fallback_message()
        if callable(speak) and text and await speak(sid, text):
            await asyncio.sleep(_speech_seconds(text))
        if callable(hangup):
            await hangup(sid)
        logger.info("Platform fallback played call_sid={}", sid)
    except Exception as exc:
        logger.warning("Platform fallback failed call_sid={}: {}", sid, exc)
