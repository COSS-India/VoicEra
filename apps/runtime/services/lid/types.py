"""Shared LID result type."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class LidResult:
    language: str
    score: float
    duration_seconds: float = 0.0
    inference_time_ms: float = 0.0
