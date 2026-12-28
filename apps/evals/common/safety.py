"""Safety guards: target allow-list and run production confirmation, pre-run summary, confirmation, and call limits."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from apps.evals.common.config import AllowList, EvalConfig, Limits
from apps.evals.common.storage import EvalStore, StatusConflict
from apps.evals.contracts import Run, Scenario, Target

_LIMIT_PREFIX = "max_calls_per_run"


def _stopped_by_limit(run: Run) -> bool:
    """The run was stopped because it reached ``max_calls_per_run``."""
    return run.status == "stopped" and (run.stop_reason or "").startswith(_LIMIT_PREFIX)


class TargetRefusedError(Exception):
    """The target is not on the allow-list, production without the run's confirmation, changed since the run was created, or the wrong agent."""


class LimitReached(Exception):
    """The run hit its ``max_calls_per_run`` limit."""


class RunNotRunning(Exception):
    """A call was attempted while the run is missing or not ``running``."""


def check_target(
    target_id: str, allowlist: AllowList, allow_production: bool
) -> Target:
    """Return the allow-list target for ``target_id``, or raise ``TargetRefusedError``."""
    entry = allowlist.find(target_id)
    if entry is None:
        raise TargetRefusedError(
            f"Target {target_id} is not on the allow-list; add it to config/allowlist.yaml"
        )
    if entry.production and not allow_production:
        raise TargetRefusedError(
            f"Target {target_id} is a production target; set allow_production on the run"
        )
    return entry


def resolve_targets(target_ids: list[str], allowlist: AllowList) -> list[Target]:
    """Resolve target ids from the allow-list when creating a run."""
    return [check_target(tid, allowlist, allow_production=True) for tid in target_ids]


def run_target(run: Run, target_id: str, allowlist: AllowList) -> Target:
    """The allow-list target for ``target_id`` in ``run``: it must be one of the run's
    targets, production needs ``run.allow_production``, and the allow-list entry must
    still equal the run's frozen copy."""
    frozen = next((t for t in run.targets if t.target_id == target_id), None)
    if frozen is None:
        raise TargetRefusedError(f"Target {target_id} is not in run {run.run_id}")
    entry = check_target(target_id, allowlist, run.allow_production)
    if entry != frozen:
        raise TargetRefusedError(
            f"Target {target_id} in allow-list changed since run {run.run_id} was created"
        )
    return entry


def _check_run_targets(run: Run, allowlist: AllowList) -> list[Target]:
    return [run_target(run, t.target_id, allowlist) for t in run.targets]


@dataclass(frozen=True)
class RunSummary:
    """Pre-run summary shown to the user before confirmation."""

    run_id: str
    targets: list[tuple[str, bool]]
    planned_calls: int
    max_parallel_calls: int
    max_calls_per_run: int
    max_call_s: float

    @property
    def over_limit(self) -> bool:
        return self.planned_calls > self.max_calls_per_run

    def to_text(self) -> str:
        targets = ", ".join(
            f"{tid} (production)" if prod else tid for tid, prod in self.targets
        )
        lines = [
            f"Run: {self.run_id}",
            f"Targets: {targets}",
            f"Planned calls: {self.planned_calls}",
            (
                f"Limits: max_parallel_calls={self.max_parallel_calls}, "
                f"max_calls_per_run={self.max_calls_per_run}, "
                f"max_call_s={self.max_call_s:g}"
            ),
        ]
        if self.over_limit:
            lines.append(
                f"Warning: planned calls ({self.planned_calls}) exceed "
                f"max_calls_per_run ({self.max_calls_per_run}); "
                f"the run will stop at {self.max_calls_per_run}."
            )
        return "\n".join(lines)


def run_summary(run: Run, planned_calls: int, config: EvalConfig) -> RunSummary:
    """Validate every target and return the pre-run summary."""
    targets = [
        (t.target_id, t.production) for t in _check_run_targets(run, config.allowlist)
    ]
    limits = config.limits
    return RunSummary(
        run_id=run.run_id,
        targets=targets,
        planned_calls=planned_calls,
        max_parallel_calls=limits.max_parallel_calls,
        max_calls_per_run=limits.max_calls_per_run,
        max_call_s=limits.max_call_s,
    )


def confirm_run(run_id: str, store: EvalStore, config: EvalConfig) -> Run:
    """Re-check targets and move a run from ``awaiting_confirmation`` to ``running``.

    This is the only code path that sets ``running``; WS3's route must require
    the VoicEra login before calling it.
    """
    run = store.get_run(run_id)
    if run is None:
        raise StatusConflict(f"run {run_id!r} not found")
    if not run.targets:
        raise ValueError(f"run {run_id!r} has no targets")
    _check_run_targets(run, config.allowlist)
    store.set_run_status(run_id, "awaiting_confirmation", "running")
    confirmed = store.get_run(run_id)
    if confirmed is None:
        raise StatusConflict(f"run {run_id!r} not found")
    return confirmed


class InstanceSlots:
    """Per-instance parallel call cap shared across all runs.

    Create one per process inside the service's long-lived event loop and pass it
    to every ``CallLimiter``.
    """

    # ponytail: in-process cap; a second worker process needs a shared counter (e.g. Mongo) before it shares the 50

    def __init__(self, cap: int) -> None:
        self._sem = asyncio.Semaphore(cap)
        self._loop: asyncio.AbstractEventLoop | None = None

    async def __aenter__(self) -> None:
        loop = asyncio.get_running_loop()
        if self._loop is None:
            self._loop = loop
        elif self._loop is not loop:
            raise RuntimeError(
                "InstanceSlots belongs to another event loop; create one inside the service's long-lived loop"
            )
        await self._sem.acquire()

    async def __aexit__(self, *exc: object) -> None:
        self._sem.release()


class CallLimiter:
    """Enforces per-run call count and per-instance concurrency for one run."""

    def __init__(
        self, run_id: str, store: EvalStore, limits: Limits, slots: InstanceSlots
    ) -> None:
        self._run_id = run_id
        self._store = store
        self._limits = limits
        self._slots = slots

    def _require_running(self, *, allow_limit_stop: bool = False) -> None:
        run = self._store.get_run(self._run_id)
        if run is None:
            raise RunNotRunning(f"run {self._run_id!r} is missing, not running")
        allowed = run.status == "running"
        if allow_limit_stop and not allowed:
            allowed = _stopped_by_limit(run)
        if not allowed:
            raise RunNotRunning(f"run {self._run_id!r} is {run.status}, not running")

    @asynccontextmanager
    async def call(self) -> AsyncIterator[None]:
        """Count a call attempt and hold one shared instance slot for its duration.

        Every call re-reads the run status, so a stop (by limit or by a user)
        blocks further calls; a user stop also blocks calls still waiting for a
        slot; calls already counted within the limit still run after a limit
        stop; calls in flight finish.
        """
        self._require_running()
        limit = self._limits.max_calls_per_run
        if not self._store.claim_call(self._run_id, limit):
            self._require_running()
            reason = f"{_LIMIT_PREFIX} ({limit}) reached"
            try:
                self._store.set_run_status(
                    self._run_id, "running", "stopped", stop_reason=reason
                )
            except StatusConflict:
                pass
            raise LimitReached(reason)
        async with self._slots:
            self._require_running(allow_limit_stop=True)
            yield

    def max_call_s(self, scenario: Scenario) -> float:
        """Effective per-call timeout in seconds.

        WS2 must enforce this; the runtime ignores its own ``call_timeout_seconds``.
        """
        return min(self._limits.max_call_s, scenario.max_duration_s)
