"""Results of scoring one call: one ``ScorerResult`` per grader, gathered in a ``CallResult``."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from apps.evals.contracts.common import SCHEMA_VERSION, ContractModel, Evidence, Verdict


class ScorerResult(ContractModel):
    """One grader's output on one call.

    Verdict rules: a check whose inputs are ``not_available`` or ``error``,
    whose behaviour was skipped, or whose judge is not yet calibrated is
    ``inconclusive``. Never ``pass`` by default.
    """

    scorer_id: str
    scorer_version: int
    value: float | bool | None
    """Raw value; ``None`` means not available (e.g. black-box)."""
    unit: str | None = None
    score: float | None = Field(default=None, ge=0, le=10)
    """PRD 0–10 scale (10 = ideal); ``None`` where no mapping is defined yet."""
    per_turn: list[float | None] | None = None
    verdict: Verdict | None = None
    """Scenario checks only."""
    gate: bool = False
    """Copied from the scenario check."""
    threshold: float | None = None
    evidence: list[Evidence] = Field(default_factory=list)
    status: Literal["ok", "not_available", "error"] = "ok"
    model: str | None = None
    """Judge model id; judge-based results only."""


class CallResult(ContractModel):
    """Everything scoring decided about one call."""

    schema_version: str = SCHEMA_VERSION
    run_id: str
    call_id: str | None
    scenario_id: str
    condition: str | None
    repeat: int = Field(ge=1)
    """Repeat number, from 1."""
    attempt: int = Field(default=1, ge=1)
    """2 or 3 after an invalid attempt was rerun."""
    status: Literal["completed", "failed", "invalid"]
    invalid_reason: str | None = None
    """The validity check that failed (SC-10)."""
    verdict: Verdict | None
    """``fail`` if any check fails; else ``inconclusive`` if any is; else ``pass``."""
    excluded_turns: list[int] = Field(default_factory=list)
    """Caller turns left out of STT scoring because the caller misspoke."""
    bundle_uri: str
    results: list[ScorerResult]
    versions: dict[str, str]
    """Suite, scorer config, judge prompts, caller and judge model ids, agent snapshot hash."""
