"""Run lifecycle (RN-1): create a run with what it records; ``common.safety`` confirms and limits it."""

from __future__ import annotations

from typing import Literal
from uuid import uuid4

from apps.evals.common.config import EvalConfig, run_versions
from apps.evals.common.safety import (
    _LIMIT_PREFIX,
    RunSummary,
    resolve_targets,
    run_summary,
)
from apps.evals.common.storage import EvalStore, StatusConflict
from apps.evals.contracts import Run, Scenario


def create_run(
    *,
    scenarios: list[Scenario],
    target_ids: list[str],
    kind: Literal["suite", "load", "calibration"],
    started_by: str,
    config: EvalConfig,
    store: EvalStore,
    model_versions: dict[str, str],
    seeds: dict[str, int],
    target_snapshots: dict[str, dict],
    allow_production: bool = False,
) -> tuple[Run, RunSummary]:
    """Save a run in ``awaiting_confirmation`` and return it with its pre-run summary (X-R10)."""
    if not scenarios:
        raise ValueError("a run has no scenarios")
    # scenario_versions is keyed by id, so a repeated id would lose a version.
    ids = [s.id for s in scenarios]
    if duplicates := sorted({i for i in ids if ids.count(i) > 1}):
        raise ValueError(f"duplicate scenario ids {duplicates}")
    if not target_ids:
        raise ValueError("a run has no targets")
    run = Run(
        run_id=f"run_{uuid4().hex}",
        targets=resolve_targets(target_ids, config.allowlist),
        allow_production=allow_production,
        scenario_versions={s.id: str(s.version) for s in scenarios},
        language=scenarios[0].language,
        kind=kind,
        started_by=started_by,
        status="awaiting_confirmation",
        versions=model_versions | run_versions(config),  # code and config win
        seeds=seeds,
        target_snapshots=target_snapshots,
        calibration_passed_at=None,
    )
    planned_calls = sum(s.repeat for s in scenarios) * len(run.targets)
    # Before the save: it refuses a production target without allow_production.
    summary = run_summary(run, planned_calls, config)
    store.save_run(run)
    return run, summary


def finish_run(run_id: str, store: EvalStore) -> Run:
    """End a running run as ``done``."""
    return _end(run_id, store, "done")


def stop_run(run_id: str, store: EvalStore, reason: str) -> Run:
    """Stop a running or unconfirmed run and save why (X-R13)."""
    reason = _required(reason)
    # safety reads this prefix as a limit stop and lets queued calls run.
    if reason.startswith(_LIMIT_PREFIX):
        reason = f"stop requested: {reason}"
    return _end(run_id, store, "stopped", reason)


def fail_run(run_id: str, store: EvalStore, reason: str) -> Run:
    """End a running or unconfirmed run as ``failed`` and save why."""
    return _end(run_id, store, "failed", _required(reason))


def _required(reason: str) -> str:
    if not reason.strip():
        raise ValueError("a stopped or failed run needs a reason")
    return reason


def _end(run_id: str, store: EvalStore, status: str, reason: str | None = None) -> Run:
    """Move a running run to ``status``; an unconfirmed one may only stop or fail.
    A run already ``stopped`` (the call limit stops it from inside ``CallLimiter``)
    is returned unchanged, with its reason."""
    # No read first, and awaiting_confirmation before running: a confirm that lands
    # at any point is then caught by the next attempt.
    sources = ("running",) if status == "done" else ("awaiting_confirmation", "running")
    for expected in sources:
        try:
            store.set_run_status(run_id, expected, status, stop_reason=reason)
            break
        except StatusConflict as exc:
            conflict = exc
    else:
        run = store.get_run(run_id)
        if run is None or run.status != "stopped":
            raise conflict
        return run
    ended = store.get_run(run_id)
    if ended is None:
        raise StatusConflict(f"run {run_id!r} not found")
    return ended
