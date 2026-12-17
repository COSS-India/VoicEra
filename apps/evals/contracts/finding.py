"""Finding: one observed problem on one call."""

from __future__ import annotations

from typing import Literal

from apps.evals.contracts.common import (
    SCHEMA_VERSION,
    CallerMode,
    ConditionTag,
    ContractModel,
    Layer,
    Severity,
)


class Finding(ContractModel):
    """One problem on one call, from a rule or a judge."""

    schema_version: str = SCHEMA_VERSION
    finding_id: str
    run_id: str
    call_ref: str
    turn: int | None
    layer: Layer
    issue_type: str
    severity: Severity
    confidence: Literal["high", "medium", "low"]
    method: Literal["rule", "judge"]
    rule_id: str | None
    root_finding_id: str | None
    """The finding this one follows from (S13-R5)."""
    downstream_effect: str | None
    condition: ConditionTag
    caller_mode: CallerMode
    evidence: dict
