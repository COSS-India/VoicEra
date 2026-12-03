"""Caller log: the eval caller's own record of a call, one JSON event per line.

Every event has a ``type`` and ``t``, in seconds from socket open. Every ``turn`` is
the caller's turn number, from 1.

Write a line with ``dump_caller_log_event`` and read one with ``parse_caller_log_event``.
Dumping a model yourself with ``exclude_defaults`` or ``exclude_unset`` drops ``type``,
and the line can no longer be read.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, TypeAdapter

from apps.evals.contracts.common import ContractModel
from apps.evals.contracts.scenario import BehaviourType


class _Event(ContractModel):
    t: float = Field(ge=0)
    """Seconds from socket open."""


class SocketOpen(_Event):
    type: Literal["socket_open"] = "socket_open"


class UtteranceStart(_Event):
    type: Literal["utterance_start"] = "utterance_start"
    turn: int = Field(ge=1)
    text: str | None = None
    """What the caller says: the scripted line or the persona's reply."""


class UtteranceEnd(_Event):
    """The exact moment the caller finished speaking. Latency and dead air count from it."""

    type: Literal["utterance_end"] = "utterance_end"
    turn: int = Field(ge=1)


class BehaviourEvent(_Event):
    """A planned behaviour fired."""

    type: Literal["behaviour"] = "behaviour"
    behaviour_id: str
    behaviour: BehaviourType
    turn: int | None = Field(default=None, ge=1)


class BehaviourSkipped(_Event):
    """A planned behaviour's trigger never came. Checks that depend on it are inconclusive."""

    type: Literal["behaviour_skipped"] = "behaviour_skipped"
    behaviour_id: str
    behaviour: BehaviourType
    reason: str


class ClearAudioReceived(_Event):
    """The agent told the caller to drop queued audio (it was interrupted)."""

    type: Literal["clear_audio_received"] = "clear_audio_received"


class CallerError(_Event):
    """A fault on the caller's side. It makes the call invalid (SC-10)."""

    type: Literal["caller_error"] = "caller_error"
    message: str
    stage: str | None = None
    """Where it failed, e.g. ``stt``, ``llm``, ``tts``, ``transport``."""


class GaveUp(_Event):
    """The persona abandoned its goal. Ground truth for the disengagement judge."""

    type: Literal["gave_up"] = "gave_up"
    turn: int | None = Field(default=None, ge=1)
    reason: str


class CallerRating(_Event):
    """The caller's own satisfaction, written after the call."""

    type: Literal["caller_rating"] = "caller_rating"
    rating: int = Field(ge=0, le=10)
    reason: str
    """One line."""


class SocketClosed(_Event):
    type: Literal["socket_closed"] = "socket_closed"
    by: Literal["caller", "agent", "timeout"]
    """Who ended the call."""


CallerLogEvent = Annotated[
    SocketOpen
    | UtteranceStart
    | UtteranceEnd
    | BehaviourEvent
    | BehaviourSkipped
    | ClearAudioReceived
    | CallerError
    | GaveUp
    | CallerRating
    | SocketClosed,
    Field(discriminator="type"),
]
"""Any caller log event, told apart by ``type``."""

CALLER_LOG_EVENT_ADAPTER: TypeAdapter[CallerLogEvent] = TypeAdapter(CallerLogEvent)


def dump_caller_log_event(event: CallerLogEvent) -> str:
    """One JSONL line for ``event``, without the newline."""
    return CALLER_LOG_EVENT_ADAPTER.dump_json(event).decode()


def parse_caller_log_event(line: str | bytes) -> CallerLogEvent:
    """Validate one JSONL line of a caller log."""
    return CALLER_LOG_EVENT_ADAPTER.validate_json(line)
