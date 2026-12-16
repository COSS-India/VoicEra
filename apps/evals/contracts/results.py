"""Results of checking a call against its scenario's rules."""

from __future__ import annotations

from typing import Literal

from apps.evals.contracts.common import SCHEMA_VERSION, ContractModel


class RuleResult(ContractModel):
    """One rule checked on one call, or on one turn of it."""

    schema_version: str = SCHEMA_VERSION
    rule_id: str
    call_ref: str
    turn: int | None
    measure: str
    value: float | None
    limit: float
    verdict: Literal["pass", "fail", "not_run"]


class WordTime(ContractModel):
    """One word with its start and end time, in seconds from the start of the
    transcribed audio (not call start)."""

    word: str
    start_s: float
    end_s: float
