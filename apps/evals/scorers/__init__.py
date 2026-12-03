"""Scoring: grader framework, timing, voice and judge graders (WS5)."""

from __future__ import annotations

from apps.evals.contracts import CallResult, Expectations, Scenario


def score_bundle(
    bundle_dir: str, scenario: Scenario, expectations: Expectations
) -> CallResult:
    """Score one call's artifact bundle against its scenario's checks.

    Runs the validity checks first, then every registered grader, then the scenario's
    check rules, and assembles the ``CallResult``. Implemented in SC-1.
    """
    raise NotImplementedError("score_bundle is implemented in SC-1")
