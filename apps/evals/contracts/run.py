"""Run: one execution of scenarios against one or more targets."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from apps.evals.contracts.common import SCHEMA_VERSION, ContractModel, Target


class Run(ContractModel):
    """One execution of scenarios against one or more targets."""

    schema_version: str = SCHEMA_VERSION
    run_id: str
    targets: list[Target]
    """Frozen copy of the allow-list entries at run creation (report snapshot); guards re-read the allow-list and never trust it."""
    allow_production: bool = False
    """The run's confirmation that it may call production targets; the allow-list marks which targets are production."""
    scenario_versions: dict[str, str]
    """Scenario id to the version run (S5-R2)."""
    language: Literal["mr"]
    kind: Literal["suite", "load", "calibration"]
    started_by: str
    status: Literal["awaiting_confirmation", "running", "done", "stopped", "failed"]
    stop_reason: str | None = None
    """Why the run was stopped early (X-R13)."""
    versions: dict[str, str]
    """Code, config, judge and ASR model ids, and prompt versions (X-R22)."""
    seeds: dict[str, int]
    target_snapshots: dict[str, dict]
    """Target id to its agent record (S15-R1)."""
    calibration_passed_at: datetime | None
    """When calibration last passed for the run's language (C-R10)."""
    baseline_of: str | None = None
    """Set when this run is accepted as a baseline (S5-R6)."""
