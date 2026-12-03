"""Shared data formats of VoicEra Evals (spec V3, Contracts tab).

These are the only formats the two tracks share. Code against them, not against another
workstream's code. A change after sign-off is its own pull request, reviewed by the other
track, and bumps ``SCHEMA_VERSION``.
"""

from apps.evals.contracts.bundle import BundleFiles, CallArtifactBundle
from apps.evals.contracts.caller_log import (
    CALLER_LOG_EVENT_ADAPTER,
    BehaviourEvent,
    BehaviourSkipped,
    CallerError,
    CallerLogEvent,
    CallerRating,
    ClearAudioReceived,
    GaveUp,
    SocketClosed,
    SocketOpen,
    UtteranceEnd,
    UtteranceStart,
    dump_caller_log_event,
    parse_caller_log_event,
)
from apps.evals.contracts.common import (
    SCHEMA_VERSION,
    CallKind,
    ContractModel,
    Evidence,
    Layer,
    Mode,
    Source,
    Target,
    Verdict,
)
from apps.evals.contracts.finding import Finding
from apps.evals.contracts.issue import Issue, IssueExample
from apps.evals.contracts.results import CallResult, ScorerResult
from apps.evals.contracts.run import Run, RunSummary
from apps.evals.contracts.scenario import (
    Behaviour,
    BehaviourType,
    Check,
    CheckOp,
    Expectations,
    Scenario,
    Trigger,
    TriggerEvent,
)

__all__ = [
    "CALLER_LOG_EVENT_ADAPTER",
    "SCHEMA_VERSION",
    "Behaviour",
    "BehaviourEvent",
    "BehaviourSkipped",
    "BehaviourType",
    "BundleFiles",
    "CallArtifactBundle",
    "CallKind",
    "CallResult",
    "CallerError",
    "CallerLogEvent",
    "CallerRating",
    "Check",
    "CheckOp",
    "ClearAudioReceived",
    "ContractModel",
    "Evidence",
    "Expectations",
    "Finding",
    "GaveUp",
    "Issue",
    "IssueExample",
    "Layer",
    "Mode",
    "Run",
    "RunSummary",
    "Scenario",
    "ScorerResult",
    "SocketClosed",
    "SocketOpen",
    "Source",
    "Target",
    "Trigger",
    "TriggerEvent",
    "UtteranceEnd",
    "UtteranceStart",
    "Verdict",
    "dump_caller_log_event",
    "parse_caller_log_event",
]
