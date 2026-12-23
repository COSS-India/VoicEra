"""How the agent decides the caller has finished speaking.

Pipecat's default is the Smart Turn model, which listens to the end of the
caller's speech and judges whether they are done. When it thinks they are not,
it waits up to 3 s of silence before letting the agent answer.

Smart Turn v3 is trained on 23 languages. Of ours it knows English, Hindi,
Marathi and Bengali, but not Tamil, Telugu, Kannada, Malayalam, Gujarati,
Punjabi, Odia or Assamese, where its "not done yet" can be wrong and hold the
reply for the full 3 s. So:

- every language Smart Turn knows: Smart Turn, with its wait capped at 1.2 s;
- any other language in the agent: a plain timer, the turn ends 0.5 s after
  the caller stops (after the VAD's own stop time), once there is a transcript.

``behaviour.end_of_turn_seconds`` overrides the timer / cap for one agent.
"""

from __future__ import annotations

from typing import Any, Iterable

from loguru import logger
from pipecat.turns.user_stop import (
    BaseUserTurnStopStrategy,
    SpeechTimeoutUserTurnStopStrategy,
    TurnAnalyzerUserTurnStopStrategy,
)

SMART_TURN_LANGUAGES = frozenset({"en", "hi", "mr", "bn"})
SMART_TURN_MAX_WAIT_SECS = 1.2
SPEECH_TIMEOUT_SECS = 0.5


def _base(code: Any) -> str:
    return str(code or "").strip().lower().replace("_", "-").split("-")[0]


def uses_smart_turn(languages: Iterable[Any]) -> bool:
    """True when Smart Turn knows every language the agent speaks."""
    codes = {_base(c) for c in languages if _base(c)}
    return bool(codes) and codes <= SMART_TURN_LANGUAGES


def _override(behaviour: dict[str, Any]) -> float | None:
    raw = behaviour.get("end_of_turn_seconds")
    if raw is None:
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if 0.1 <= value <= 5 else None


def turn_stop_strategies(languages: Iterable[Any], behaviour: dict[str, Any]) -> list[BaseUserTurnStopStrategy]:
    languages = list(languages)
    override = _override(behaviour)
    if uses_smart_turn(languages):
        from pipecat.audio.turn.smart_turn.base_smart_turn import SmartTurnParams

        from apps.runtime.services.pipecat.smart_turn import SharedSmartTurnAnalyzerV3

        wait = override or SMART_TURN_MAX_WAIT_SECS
        logger.info("Turn ending: Smart Turn, max wait {:.1f}s (languages {})", wait, languages)
        return [
            TurnAnalyzerUserTurnStopStrategy(
                turn_analyzer=SharedSmartTurnAnalyzerV3(params=SmartTurnParams(stop_secs=wait))
            )
        ]
    timeout = override or SPEECH_TIMEOUT_SECS
    logger.info("Turn ending: {:.1f}s after speech (languages {})", timeout, languages)
    return [SpeechTimeoutUserTurnStopStrategy(user_speech_timeout=timeout)]
