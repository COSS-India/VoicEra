"""Judge rubrics and the verdicts they produce."""

from __future__ import annotations

from typing import Literal

from apps.evals.contracts.common import SCHEMA_VERSION, ContractModel

_Outcome = Literal["pass", "fail", "unclear", "not_run"]


class Rubric(ContractModel):
    """One judge check: its prompt and the shape of the answer."""

    schema_version: str = SCHEMA_VERSION
    id: str
    version: str
    check: str
    system: str
    """System prompt."""
    instructions: str
    output_schema: dict
    """JSON Schema of the judge's answer."""


class JudgeVerdict(ContractModel):
    """A judge's verdict on one turn."""

    schema_version: str = SCHEMA_VERSION
    check: str
    rubric_id: str
    call_ref: str
    turn: int
    verdict: _Outcome
    reason_en: str
    """The reason, in English."""
    quotes: list[str]
    backend: str
    model_id: str
    prompt_version: str
    runs: int
    """Number of judge runs behind the verdict."""
    agreement: float
    """Share of the runs that agree with the verdict."""
    cross_check_verdict: _Outcome | None = None
    """A second judge's verdict, on sampled turns (X-R5)."""
