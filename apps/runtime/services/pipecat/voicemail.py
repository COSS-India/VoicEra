"""Hang up when voicemail, not a person, picks up an outbound call.

Carriers report a voicemail pick-up as an ordinary answer, so it is recognised
from what the callee's side says first. Phrases rather than an LLM tool: some
agents' models can't call tools, and this adds no delay to the call.
"""

from __future__ import annotations

import re
from typing import Any

from loguru import logger
from pipecat.processors.aggregators.llm_response_universal import UserTurnStoppedMessage

from apps.runtime.services.backend import backend_client
from apps.runtime.services.pipecat.lifecycle import SessionContext

# A pause can split a greeting over a few turns; later on, a person is talking.
_TURNS_CHECKED = 3

# Only wording a recording uses. "Voicemail" or "leave a message" alone would
# also match a person ("I got your voicemail", "can I leave a message?").
# "Tone" and "beep" in an Indian script: speech recognition also writes an
# English greeting that way when the agent speaks an Indian language.
_TONE_WORDS = (
    "टोन|बीप|টোন|বিপ|ટોન|બીપ|ਟੋਨ|ਬੀਪ|ଟୋନ୍|ବିପ୍|டோன்|பீப்|టోన్|బీప్|ಟೋನ್|ಬೀಪ್|ടോൺ|ബീപ്"
)
_GREETING = re.compile(
    r"(?:forwarded|transferred|diverted) to (?:an? |the )?(?:automated )?voice[- ]?(?:mail|messag)"
    r"|(?:at|after) the (?:tone|beep)"
    r"|please leave (?:a|your) (?:name|message)(?! with)"
    r"|reached the voice[- ]?mail"
    r"|record your message"
    r"|finished recording"
    r"|(?<!my )(?:mail ?box|voice[- ]?mail) is full(?! of)"
    rf"|(?<!\S)(?:{_TONE_WORDS})(?![^\s,.!?।])",
    re.IGNORECASE,
)


def is_voicemail_greeting(text: str) -> bool:
    return bool(_GREETING.search(" ".join(text.split())))


def register_voicemail_handler(user_aggregator: Any, worker: Any, ctx: SessionContext) -> None:
    """Mark the call as voicemail and end it before the agent replies."""
    heard: list[str] = []

    @user_aggregator.event_handler("on_user_turn_stopped")
    async def on_user_turn_stopped(
        aggregator: Any, strategy: Any, message: UserTurnStoppedMessage
    ) -> None:
        if ctx.voicemail or not message.content or len(heard) == _TURNS_CHECKED:
            return
        heard.append(message.content)
        if not is_voicemail_greeting(" ".join(heard)):
            return
        logger.info("Voicemail picked up; ending {}", ctx.session_label)
        ctx.voicemail = True
        # First, so a slow save can't leave time for the agent to reply.
        await worker.cancel(reason="voicemail")
        # Not left to the end-of-call update: the console stops following the
        # call at the carrier's hangup report, which can arrive before it.
        try:
            await backend_client.update_call(ctx.call_id, ctx.org_id, {"call_response": "voicemail"})
        except Exception as exc:  # noqa: BLE001
            logger.warning("Voicemail update failed call_id={}: {}", ctx.call_id, exc)
