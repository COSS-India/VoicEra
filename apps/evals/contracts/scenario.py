"""Scenario and expectations: the YAML files a suite is written in.

A scenario describes one simulated call: who the caller is, what they say and do, and
which checks decide pass or fail. Expectations hold the per-agent values those checks
compare against, referenced from a check as ``expect.<key>``.

Quote ids in YAML (``id: "3.1"``): unquoted, ``3.1`` is read as a number.
"""

from __future__ import annotations

import re
from typing import Literal, Self

from pydantic import Field, field_validator, model_validator

from apps.evals.contracts.common import SCHEMA_VERSION, ContractModel, Layer

BehaviourType = Literal["pause", "interrupt", "ack", "silence", "clip", "hangup"]
TriggerEvent = Literal[
    "socket_open",
    "agent_speech_start",
    "agent_speech_end",
    "utterance_start",
    "utterance_end",
]
"""``socket_open``, ``utterance_start`` and ``utterance_end`` are the caller log events
of the same name (the caller's own speech); the ``agent_speech_*`` events are the
agent's turns as the caller hears them."""
CheckOp = Literal["<", "<=", ">", ">=", "==", "!="]

EXPECT_PREFIX = "expect."
_EXPECT_REF = re.compile(r"expect\.([a-z][a-z0-9_]*)")


class Expectations(ContractModel):
    """Per-agent expected values, one key per value, all optional.

    In full mode several are read from the agent config, and the expectations file
    overrides them (spec WS7). Each key's description names the scenario checks that
    use it. A new key is a contract change.
    """

    schema_version: str = SCHEMA_VERSION
    intro_ref_secs: float | None = None
    """1.3: expected intro length."""
    intro_tolerance_secs: float | None = None
    """1.3: allowed deviation from ``intro_ref_secs``."""
    prompt_cue_max_secs: float | None = None
    """1.4: longest wait for the agent's prompt cue."""
    reprompt_interval_secs: float | None = None
    """2.1: time between re-prompts when the caller is silent."""
    reprompt_tolerance_secs: float | None = None
    """2.1: allowed deviation from ``reprompt_interval_secs``."""
    reprompt_count: int | None = Field(default=None, ge=0)
    """2.2: number of re-prompts before the agent hangs up."""
    barge_in_stop_max_ms: float | None = None
    """3.1: longest time for the agent to stop after a valid interruption."""
    thinking_pause_max_ms: float | None = None
    """4.2: longest caller pause the agent must wait through."""
    latency_p90_max_secs: float | None = None
    """6.1: p90 response latency limit."""
    lookup_latency_max_secs: float | None = None
    """6.2: response latency limit on turns with a lookup."""
    volume_spread_max_db: float | None = None
    """8.6: largest loudness spread across agent turns."""
    pitch_band: tuple[float, float] | None = None
    """16.2: expected pitch range of the agent's voice, low and high, in Hz."""
    wer_margin_vs_baseline: float | None = None
    """7.2, 11.x, 12.x: allowed WER increase over the clean baseline."""
    filler_phrases: list[str] | None = None
    """6.2: the agent's hold phrases, for filler frequency."""

    @field_validator("pitch_band")
    @classmethod
    def _band_is_ordered(
        cls, band: tuple[float, float] | None
    ) -> tuple[float, float] | None:
        if band is not None and band[0] >= band[1]:
            raise ValueError("pitch_band must be [low, high] with low < high")
        return band


class Trigger(ContractModel):
    """When a behaviour fires, e.g. 2 s into the agent's second turn:
    ``{event: agent_speech_start, turn: 2, after_s: 2}``."""

    event: TriggerEvent
    turn: int | None = Field(default=None, ge=1)
    """Which occurrence of the event, from 1: the agent's nth turn for
    ``agent_speech_*``, the caller's nth utterance for ``utterance_*``. ``None``: the
    first."""
    after_s: float = Field(default=0, ge=0)
    """Delay after the event, in seconds."""


class Behaviour(ContractModel):
    """A planned caller action, logged as ``behaviour`` or ``behaviour_skipped``."""

    id: str
    """Unique within the scenario; checks list it in ``depends_on``."""
    type: BehaviourType
    at: Trigger
    duration_s: float | None = Field(default=None, gt=0)
    """Required for ``pause`` and ``silence``."""
    text: str | None = None
    """What the caller says, for ``interrupt`` and ``ack``."""
    clip: str | None = None
    """Name of a sound from the conditions catalogue. Required for ``clip``."""

    @model_validator(mode="after")
    def _required_params(self) -> Self:
        if self.type in ("pause", "silence") and self.duration_s is None:
            raise ValueError(f"a {self.type} behaviour needs duration_s")
        if self.type == "clip" and not self.clip:
            raise ValueError("a clip behaviour needs clip")
        return self


class Check(ContractModel):
    """A pass/fail rule on one grader's value, e.g.
    ``{id: "3.1", scorer: user_barge_in_yield_ms, op: "<=",
    value: expect.barge_in_stop_max_ms}``."""

    id: str
    """Acceptance-criterion id from the scenario sheet, e.g. ``"3.1"``."""
    scorer: str
    """Id of the grader whose value is compared."""
    op: CheckOp
    value: float | bool | str
    """A number or boolean, or ``expect.<key>`` to read it from the expectations."""
    gate: bool = False
    """The run fails if this check fails on any call."""
    depends_on: list[str] = Field(default_factory=list)
    """Ids of behaviours this check needs. If one is skipped, the check is
    inconclusive."""

    @field_validator("value")
    @classmethod
    def _value_ref_is_known(cls, value: float | bool | str) -> float | bool | str:
        if isinstance(value, str):
            match = _EXPECT_REF.fullmatch(value)
            if match is None:
                raise ValueError(
                    f"string values must be '{EXPECT_PREFIX}<key>', got {value!r}"
                )
            key = match.group(1)
            if key == "schema_version" or key not in Expectations.model_fields:
                raise ValueError(f"unknown expectation key {key!r}")
        return value


class Scenario(ContractModel):
    """One simulated call: the caller's persona, script and behaviours, and the checks
    that decide pass or fail."""

    schema_version: str = SCHEMA_VERSION
    id: str
    title: str
    layer: Layer
    language: str
    """BCP 47 code of the language the caller speaks, e.g. ``mr-IN``."""
    persona: str
    """Who the caller is and how they speak; drives the caller's LLM."""
    goal: str
    """What the caller is trying to get done."""
    script: list[str] = Field(default_factory=list)
    """Lines the caller says in order. Empty: the persona speaks freely."""
    behaviours: list[Behaviour] = Field(default_factory=list)
    checks: list[Check] = Field(min_length=1)
    conditions: list[str] = Field(default_factory=list)
    """Names from the conditions catalogue. Each one is a separate call."""
    repeats: int | None = Field(default=None, ge=1)
    """``None``: the suite's value (3 in core, 1 in smoke)."""
    max_duration_s: float = Field(gt=0)
    """The caller hangs up at this point if the call is still going, logged as
    ``socket_closed`` with ``by: timeout``."""
    pair: str | None = None
    """Id of the paired must-not scenario, or why there is none."""
    origin: str | None = None
    """Where the scenario came from, e.g. ``issue/<issue_id>`` for one exported from
    an issue."""

    @model_validator(mode="after")
    def _ids_are_consistent(self) -> Self:
        behaviour_ids = [b.id for b in self.behaviours]
        _require_unique("behaviour", behaviour_ids)
        _require_unique("check", [c.id for c in self.checks])
        known = set(behaviour_ids)
        for check in self.checks:
            unknown = [b for b in check.depends_on if b not in known]
            if unknown:
                raise ValueError(
                    f"check {check.id} depends on unknown behaviours {unknown}"
                )
        return self


def _require_unique(kind: str, ids: list[str]) -> None:
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    if duplicates:
        raise ValueError(f"duplicate {kind} ids {duplicates}")
