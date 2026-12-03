"""Finding: one observed problem on one call. The input to failure analysis."""

from __future__ import annotations

from datetime import datetime
from typing import Self

from pydantic import model_validator

from apps.evals.contracts.common import SCHEMA_VERSION, ContractModel, Source


class Finding(ContractModel):
    """One problem on one call, reported by a tester, a grader or a monitor."""

    schema_version: str = SCHEMA_VERSION
    finding_id: str
    source: Source
    instance: str
    call_id: str
    check: str | None = None
    """Metric or scenario-check id, e.g. ``unexpected_dead_air``."""
    description: str | None = None
    """Free text. At least one of ``check`` and ``description`` is required."""
    t: float | None = None
    """Seconds from call start."""
    turn: int | None = None
    value: float | None = None
    threshold: float | None = None
    reported_by: str | None = None
    reported_at: datetime
    run_id: str | None = None

    @model_validator(mode="after")
    def _check_or_description(self) -> Self:
        if not (self.check or "").strip() and not (self.description or "").strip():
            raise ValueError("a finding needs a check or a description")
        return self
