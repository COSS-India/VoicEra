"""Run: one suite executed against one target, and its summary."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field

from apps.evals.contracts.common import SCHEMA_VERSION, ContractModel, Mode, Target


class RunSummary(ContractModel):
    calls: dict[str, int]
    """Counts by key: ``completed``, ``failed``, ``invalid``, ``reruns``."""
    pass_rate: float | None = Field(ge=0, le=1)
    """Passed checks ÷ decided checks (inconclusive left out). ``None`` when no check
    was decided."""
    pass_k: float | None = Field(ge=0, le=1)
    """Share of scenarios that passed on every repeat. ``None`` when no scenario was
    decided."""
    inconclusive_rate: float = Field(ge=0, le=1)
    intermittent: list[str]
    """Ids of scenarios that passed on some repeats only."""
    gates_passed: bool
    regressions: int | None = None
    """Set when the run is compared to another (``compare_to``)."""
    outcome: Literal["pass", "fail"]
    """``fail`` on a failed gate or a regression; drives the CLI exit code."""


class Run(ContractModel):
    """One suite executed against one target."""

    schema_version: str = SCHEMA_VERSION
    run_id: str
    target: Target
    target_agent_snapshot: dict | None
    suite: str
    mode: Mode
    started_by: str
    status: Literal["queued", "running", "scoring", "done", "cancelled", "failed"]
    started_at: datetime
    finished_at: datetime | None
    call_ids: list[str]
    compare_to: str | None = None
    summary: RunSummary | None = None
