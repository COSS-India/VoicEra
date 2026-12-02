"""Keypad (DTMF) capability per telephony provider, and what VoicEra does about it.

VoicEra cannot detect at call time that a provider will *never* send keypad
events: a provider that does not support them looks exactly like a caller who
has not pressed anything yet. So the decision is made up front, per provider,
from documented evidence, and the caller is never asked to type-only.

Support levels
  documented  provider's own streaming spec lists a ``dtmf`` event
  unverified  serializer handles ``dtmf`` but nothing on file proves the provider
              sends it on the live stream; keypad is switched on in trial mode
              and the first keypress per call is logged as evidence
  none        no keypad path (e.g. browser WebSocket test calls)
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from loguru import logger
from pipecat.frames.frames import Frame, InputDTMFFrame
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

# Keyed by serializer class name so no provider module has to change.
_PROVIDERS: dict[str, tuple[str, str, str]] = {
    "PlivoFrameSerializer": (
        "plivo",
        "documented",
        "https://www.plivo.com/docs/voice/audio-streaming/audio-streaming",
    ),
    "Go2MarketFrameSerializer": (
        "go2market",
        "documented",
        "Go2Market bi-directional streaming guide v2.0 (cited in go2market/stream_protocol.py)",
    ),
    "VobizFrameSerializer": (
        "vobiz",
        "unverified",
        "inherits Plivo dtmf handling; no Vobiz streaming spec on file",
    ),
    "ViFrameSerializer": (
        "vi",
        "unverified",
        "no Vi DIY Streaming spec on file; serializer guesses two JSON shapes",
    ),
}


@dataclass(frozen=True)
class KeypadDecision:
    provider: str
    provider_support: str      # documented | unverified | none
    keypad_input: str          # on | on_trial | off
    prompt_mode: str           # say_or_type | say_only
    reason: str
    evidence: str

    @property
    def aggregator_enabled(self) -> bool:
        return self.keypad_input in ("on", "on_trial")

    def as_prompt_variables(self) -> dict[str, str]:
        """Exposed to agent prompts as {{keypad_input}} and {{input_mode}}."""
        return {"keypad_input": self.keypad_input, "input_mode": self.prompt_mode}

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def resolve_keypad_input(serializer: Any, behaviour: dict[str, Any]) -> KeypadDecision:
    cls = type(serializer).__name__
    provider, support, evidence = _PROVIDERS.get(cls, (cls, "none", "no dtmf handling known"))
    requested = bool((behaviour.get("dtmf") or {}).get("enabled"))

    if not requested:
        return KeypadDecision(provider, support, "off", "say_only",
                              "agent has not enabled keypad input", evidence)
    if support == "documented":
        return KeypadDecision(provider, support, "on", "say_or_type",
                              "provider documents keypad events on the stream", evidence)
    if support == "unverified":
        return KeypadDecision(provider, support, "on_trial", "say_or_type",
                              "keypad enabled but unproven for this provider; speech stays "
                              "available and first keypress per call is logged", evidence)
    return KeypadDecision(provider, support, "off", "say_only",
                          "provider does not deliver keypad events; speech only", evidence)


class KeypadEvidenceProbe(FrameProcessor):
    """Logs the first keypress seen on a call: production proof that a provider delivers DTMF."""

    def __init__(self, decision: KeypadDecision, call_id: str | None, **kwargs):
        super().__init__(**kwargs)
        self._decision = decision
        self._call_id = call_id
        self._seen = False

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, InputDTMFFrame) and not self._seen:
            self._seen = True
            logger.info(
                "keypad_evidence provider={} support={} call_id={} first_key_received=true",
                self._decision.provider, self._decision.provider_support, self._call_id,
            )
        await self.push_frame(frame, direction)
