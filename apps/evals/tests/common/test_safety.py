"""Safety guards: allow-list + production flag, pre-run summary, confirm, and call limits."""

from __future__ import annotations

import asyncio

import pytest
import yaml

from apps.evals.common.config import AllowList, EvalConfig
from apps.evals.common.safety import (
    CallLimiter,
    InstanceSlots,
    LimitReached,
    RunNotRunning,
    TargetRefusedError,
    check_target,
    confirm_run,
    resolve_targets,
    run_summary,
)
from apps.evals.common.storage import EvalStore, StatusConflict
from apps.evals.contracts import Run, Scenario
from apps.evals.tests.common.test_storage import (
    BUCKET,
    FIXTURES,
    FakeDb,
    FakeS3,
    sample,
)
from apps.evals.tests.common.test_target_client import TARGET, make_config


def cfg(
    *, production: bool = False, listed: bool = True, **limit_updates
) -> EvalConfig:
    base = make_config()
    entries = (
        [base.allowlist.entries[0].model_copy(update={"production": production})]
        if listed
        else []
    )
    limits = (
        base.limits.model_copy(update=limit_updates) if limit_updates else base.limits
    )
    return EvalConfig(
        limits=limits,
        thresholds=base.thresholds,
        allowlist=AllowList(entries=entries),
        version=base.version,
    )


def make_run(store: EvalStore, run_id: str = "run_001", **updates) -> Run:
    updates.setdefault("status", "awaiting_confirmation")
    updates.setdefault("targets", [TARGET.model_dump()])
    updates.setdefault("allow_production", False)
    run = sample(Run, "run.json", run_id=run_id, **updates)
    store.save_run(run)
    return run


@pytest.fixture
def store() -> EvalStore:
    return EvalStore(FakeDb(), FakeS3(), BUCKET)


def test_check_target_rules() -> None:
    with pytest.raises(TargetRefusedError, match="not on the allow-list"):
        check_target("staging-agent", cfg(listed=False).allowlist, False)
    prod = cfg(production=True).allowlist
    with pytest.raises(
        TargetRefusedError, match="production target.*allow_production on the run"
    ):
        check_target("staging-agent", prod, False)
    assert check_target("staging-agent", prod, True).production is True
    assert check_target("staging-agent", cfg().allowlist, False) == TARGET


def test_resolve_targets_returns_entries_and_refuses_unknown() -> None:
    allowlist = cfg().allowlist
    assert resolve_targets(["staging-agent"], allowlist) == [TARGET]
    with pytest.raises(TargetRefusedError, match="not on the allow-list"):
        resolve_targets(["nope"], allowlist)


def test_run_summary_fields_text_and_refusal() -> None:
    prod_target = TARGET.model_copy(update={"production": True})
    run = sample(
        Run,
        "run.json",
        targets=[prod_target.model_dump()],
        allow_production=True,
    )
    config = cfg(
        production=True, max_parallel_calls=4, max_calls_per_run=10, max_call_s=90
    )
    ok = run_summary(run, 10, config)
    assert (ok.run_id, ok.targets, ok.planned_calls, ok.over_limit) == (
        run.run_id,
        [("staging-agent", True)],
        10,
        False,
    )
    assert (ok.max_parallel_calls, ok.max_calls_per_run, ok.max_call_s) == (4, 10, 90)
    text = ok.to_text()
    for part in (
        "staging-agent (production)",
        "max_parallel_calls=4",
        "max_calls_per_run=10",
        "max_call_s=90",
    ):
        assert part in text
    assert "Warning:" not in text
    over = run_summary(run, 12, config)
    assert over.over_limit is True and "stop at 10" in over.to_text()
    with pytest.raises(TargetRefusedError):
        run_summary(run, 1, cfg(listed=False))
    unconfirmed = run.model_copy(update={"allow_production": False})
    with pytest.raises(
        TargetRefusedError, match="production target.*allow_production on the run"
    ):
        run_summary(unconfirmed, 1, config)


def test_confirm_run_transitions_and_rechecks(store: EvalStore) -> None:
    make_run(store)
    config = cfg()
    assert confirm_run("run_001", store, config).status == "running"
    assert store.get_run("run_001").status == "running"
    with pytest.raises(StatusConflict):
        confirm_run("run_001", store, config)
    make_run(store, "run_002")
    with pytest.raises(TargetRefusedError):
        confirm_run("run_002", store, cfg(listed=False))
    assert store.get_run("run_002").status == "awaiting_confirmation"
    with pytest.raises(StatusConflict):
        confirm_run("missing", store, config)


def test_confirm_run_refuses_production_without_run_flag(store: EvalStore) -> None:
    make_run(
        store,
        "run_prod",
        targets=[TARGET.model_copy(update={"production": True}).model_dump()],
    )
    with pytest.raises(
        TargetRefusedError, match="production target.*allow_production on the run"
    ):
        confirm_run("run_prod", store, cfg(production=True))
    assert store.get_run("run_prod").status == "awaiting_confirmation"


@pytest.mark.parametrize(
    "change",
    [
        {"api_base_url": "https://other.example.com"},
        {"agent_id": "agent_999"},
    ],
    ids=["api-changed", "agent-changed"],
)
def test_confirm_run_and_summary_refuse_changed_allowlist(
    store: EvalStore, change: dict[str, str]
) -> None:
    run = make_run(store, "run_drift")
    base = cfg()
    changed = EvalConfig(
        limits=base.limits,
        thresholds=base.thresholds,
        allowlist=AllowList(entries=[TARGET.model_copy(update=change)]),
        version=base.version,
    )
    with pytest.raises(TargetRefusedError, match="allow-list changed since run"):
        run_summary(run, 1, changed)
    with pytest.raises(TargetRefusedError, match="allow-list changed since run"):
        confirm_run("run_drift", store, changed)
    assert store.get_run("run_drift").status == "awaiting_confirmation"


@pytest.mark.asyncio
async def test_call_limiter_enforces_parallel_and_run_cap(store: EvalStore) -> None:
    make_run(store, status="running")
    limits = cfg(max_parallel_calls=2, max_calls_per_run=3).limits
    limiter = CallLimiter(
        "run_001", store, limits, InstanceSlots(limits.max_parallel_calls)
    )
    in_flight = peak = ran = refused = 0
    gate = asyncio.Event()

    async def worker() -> None:
        nonlocal in_flight, peak, ran, refused
        try:
            async with limiter.call():
                in_flight += 1
                peak = max(peak, in_flight)
                ran += 1
                if ran == 2:
                    gate.set()
                await gate.wait()
                await asyncio.sleep(0)
                in_flight -= 1
        except (LimitReached, RunNotRunning):
            refused += 1

    await asyncio.gather(*(worker() for _ in range(5)))
    assert (peak, ran, refused) == (2, 3, 2)
    run = store.get_run("run_001")
    assert (run.status, run.stop_reason) == ("stopped", "max_calls_per_run (3) reached")


@pytest.mark.asyncio
async def test_instance_slots_shared_across_runs(store: EvalStore) -> None:
    make_run(store, "r1", status="running")
    make_run(store, "r2", status="running")
    limits = cfg(max_parallel_calls=2, max_calls_per_run=5).limits
    slots = InstanceSlots(2)
    lim1, lim2 = (
        CallLimiter("r1", store, limits, slots),
        CallLimiter("r2", store, limits, slots),
    )
    in_flight = peak = 0

    async def worker(lim: CallLimiter) -> None:
        nonlocal in_flight, peak
        async with lim.call():
            in_flight += 1
            peak = max(peak, in_flight)
            await asyncio.sleep(0.01)
            in_flight -= 1

    await asyncio.gather(worker(lim1), worker(lim1), worker(lim2), worker(lim2))
    assert peak == 2


@pytest.mark.asyncio
async def test_failed_call_frees_slot_and_counts(store: EvalStore) -> None:
    make_run(store, status="running")
    limits = cfg(max_parallel_calls=1, max_calls_per_run=2).limits
    limiter = CallLimiter("run_001", store, limits, InstanceSlots(1))
    with pytest.raises(RuntimeError, match="boom"):
        async with limiter.call():
            raise RuntimeError("boom")
    async with limiter.call():
        pass
    with pytest.raises(LimitReached):
        async with limiter.call():
            pass
    assert store.get_run("run_001").stop_reason == "max_calls_per_run (2) reached"


def test_max_call_s_picks_smaller(store: EvalStore) -> None:
    limiter = CallLimiter(
        "run_001", store, cfg(max_call_s=120).limits, InstanceSlots(1)
    )
    base = yaml.safe_load((FIXTURES / "scenario.yaml").read_text())
    s1 = Scenario.model_validate(base | {"max_duration_s": 60})
    s2 = Scenario.model_validate(base | {"max_duration_s": 300})
    assert (limiter.max_call_s(s1), limiter.max_call_s(s2)) == (60, 120)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["awaiting_confirmation", "stopped", "failed", None])
async def test_call_limiter_refuses_non_running_without_counting(
    store: EvalStore, status: str | None
) -> None:
    if status is not None:
        make_run(store, status=status)
    limits = cfg(max_parallel_calls=1, max_calls_per_run=2).limits
    limiter = CallLimiter(
        "run_001", store, limits, InstanceSlots(limits.max_parallel_calls)
    )
    expected = "missing" if status is None else status
    with pytest.raises(
        RunNotRunning, match=rf"run 'run_001' is {expected}, not running"
    ):
        async with limiter.call():
            pass
    if status is None:
        make_run(store, status="running")
    else:
        store.db["eval_runs"].update_one(
            {"_id": "run_001"}, {"$set": {"doc.status": "running"}}
        )
    for _ in range(2):
        async with limiter.call():
            pass
    with pytest.raises(LimitReached):
        async with limiter.call():
            pass


@pytest.mark.asyncio
async def test_call_limiter_blocks_after_mid_run_stop(store: EvalStore) -> None:
    make_run(store, status="running")
    limits = cfg(max_parallel_calls=1, max_calls_per_run=5).limits
    limiter = CallLimiter(
        "run_001", store, limits, InstanceSlots(limits.max_parallel_calls)
    )
    async with limiter.call():
        pass
    store.set_run_status("run_001", "running", "stopped", stop_reason="user stop")
    with pytest.raises(RunNotRunning, match="stopped"):
        async with limiter.call():
            pass


def test_instance_slots_rejects_second_event_loop() -> None:
    slots = InstanceSlots(2)

    async def enter() -> None:
        async with slots:
            pass

    asyncio.run(enter())
    with pytest.raises(RuntimeError, match="another event loop"):
        asyncio.run(enter())


def test_confirm_run_refuses_a_run_with_no_targets(store: EvalStore) -> None:
    make_run(store)
    store.save_run(store.get_run("run_001").model_copy(update={"targets": []}))
    with pytest.raises(ValueError, match="no targets"):
        confirm_run("run_001", store, cfg())
    assert store.get_run("run_001").status == "awaiting_confirmation"


@pytest.mark.asyncio
async def test_limit_reached_even_if_run_was_already_stopped(
    store: EvalStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_run(store, status="running")
    limiter = CallLimiter(
        "run_001", store, cfg(max_calls_per_run=1).limits, InstanceSlots(1)
    )
    async with limiter.call():
        pass
    real = store.set_run_status

    def lose_race(*a, **k):
        real("run_001", "running", "stopped", stop_reason="user stop")
        return real(*a, **k)  # second move now conflicts

    monkeypatch.setattr(store, "set_run_status", lose_race)
    with pytest.raises(LimitReached):
        async with limiter.call():
            pass
    assert store.get_run("run_001").stop_reason == "user stop"


@pytest.mark.asyncio
async def test_call_count_survives_a_new_limiter(store: EvalStore) -> None:
    make_run(store, status="running")
    limits = cfg(max_calls_per_run=2).limits
    first = CallLimiter("run_001", store, limits, InstanceSlots(1))
    for _ in range(2):
        async with first.call():
            pass
    restarted = CallLimiter("run_001", store, limits, InstanceSlots(1))
    with pytest.raises(LimitReached):
        async with restarted.call():
            pass


@pytest.mark.asyncio
async def test_two_limiters_share_the_run_limit(store: EvalStore) -> None:
    make_run(store, status="running")
    limits = cfg(max_calls_per_run=3).limits
    lim_a = CallLimiter("run_001", store, limits, InstanceSlots(1))
    lim_b = CallLimiter("run_001", store, limits, InstanceSlots(1))
    for lim in (lim_a, lim_b, lim_a):
        async with lim.call():
            pass
    with pytest.raises(LimitReached):
        async with lim_b.call():
            pass


@pytest.mark.asyncio
async def test_stop_blocks_calls_waiting_for_a_slot(store: EvalStore) -> None:
    make_run(store, status="running")
    limiter = CallLimiter(
        "run_001", store, cfg(max_calls_per_run=5).limits, InstanceSlots(1)
    )
    entered, release = asyncio.Event(), asyncio.Event()
    second_ran = False

    async def hold() -> None:
        async with limiter.call():
            entered.set()
            await release.wait()

    async def second() -> None:
        nonlocal second_ran
        async with limiter.call():
            second_ran = True

    first = asyncio.create_task(hold())
    await entered.wait()
    queued = asyncio.create_task(second())
    await asyncio.sleep(0)
    store.set_run_status("run_001", "running", "stopped", stop_reason="user stop")
    release.set()
    await first
    with pytest.raises(RunNotRunning):
        await queued
    assert second_ran is False


@pytest.mark.asyncio
async def test_claim_refused_after_stop_reports_not_running(
    store: EvalStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_run(store, status="running")
    limiter = CallLimiter(
        "run_001", store, cfg(max_calls_per_run=5).limits, InstanceSlots(1)
    )
    real = store.claim_call

    def stop_then_claim(run_id: str, limit: int) -> bool:
        store.set_run_status(run_id, "running", "stopped", stop_reason="user stop")
        return real(run_id, limit)

    monkeypatch.setattr(store, "claim_call", stop_then_claim)
    with pytest.raises(RunNotRunning):
        async with limiter.call():
            pass
    assert store.get_run("run_001").stop_reason == "user stop"
