"""Issue: a group of findings with a suspected layer. The output of failure analysis."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field

from apps.evals.contracts.common import SCHEMA_VERSION, ContractModel, Layer


class IssueExample(ContractModel):
    call_id: str
    t: float | None = None
    clip_uri: str | None = None
    """Audio clip of ±5 s around ``t``."""


class Issue(ContractModel):
    """Findings that share a cause, with the layer most likely at fault."""

    schema_version: str = SCHEMA_VERSION
    issue_id: str
    analysis_id: str
    title: str
    signature: str
    """Stable key: check or cluster + scenario category + layer."""
    suspected_layer: Layer
    confidence: float = Field(ge=0, le=1)
    reason: str
    """Which attribution rule fired, and why."""
    finding_ids: list[str]
    count: int = Field(ge=0)
    call_ids: list[str]
    intermittency: dict | None = None
    """E.g. ``{"failed": 3, "total": 9, "rate": 0.33}``."""
    status_vs_previous: Literal["new", "still_failing", "fixed"] | None = None
    first_seen: datetime
    last_seen: datetime
    examples: list[IssueExample] = Field(max_length=3)
    """Up to 3."""
