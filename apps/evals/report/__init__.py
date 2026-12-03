"""Reports: aggregation and the static HTML report (WS6)."""

from __future__ import annotations

from apps.evals.contracts import CallResult, Issue, Run


def render_report(
    run: Run, results: list[CallResult], issues: list[Issue]
) -> tuple[dict, str]:
    """Build a run's report. Returns the report JSON and the HTML."""
    raise NotImplementedError("render_report is implemented in WS6")
