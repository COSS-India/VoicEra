"""Run lifecycle (RN-1): create, confirm, stop on limits, end. Fakes only, no network."""

from __future__ import annotations

import asyncio
from functools import partial

import pytest
import yaml

from apps.evals.common.config import AllowList, EvalConfig
from apps.evals.common.safety import (
    CallLimiter,
    InstanceSlots,
    LimitReached,
    RunNotRunning,
    TargetRefusedError,
    confirm_run,
)
from apps.evals.common.storage import EvalStore, StatusConflict
from apps.evals.contracts import Scenario
from apps.evals.runs.lifecycle import create_run, fail_run, finish_run, stop_run
from apps.evals.tests.common.test_safety import cfg
from apps.evals.tests.common.test_storage import BUCKET, FIXTURES, FakeDb, FakeS3
from apps.evals.tests.common.test_target_client import TARGET


@pytest.fixture
def store() -> EvalStore:
    return EvalStore(FakeDb(), FakeS3(), BUCKET)


def scenario(**updates) -> Scenario:
    data = yaml.safe_load((FIXTURES / "scenario.yaml").read_text())
    return Scenario.model_validate(data | updates)


def create(store: EvalStore, **updates):
    args = {
        "scenarios": [scenario()],
        "target_ids": ["staging-agent"],
        "kind": "suite",
        "started_by": "tester@example.com",
        "model_versions": {},
        "seeds": {},
        "target_snapshots": {},
        "config": cfg(),
        "store": store,
    }
    return create_run(**args | updates)


def test_create_saves_a_run_awaiting_confirmation(store: EvalStore) -> None:
    run, summary = create(store)
    saved = store.get_run(run.run_id)
    assert saved == run
    assert summary.run_id == run.run_id
    assert saved.status == "awaiting_confirmation"
    assert saved.targets == [TARGET]
    assert saved.scenario_versions == {"cotton-pink-bollworm-01": "3"}
    assert (saved.kind, saved.started_by, saved.language, saved.allow_production) == (
        "suite",
        "tester@example.com",
        "mr",
        False,
    )
    assert create(store)[0].run_id != run.run_id


def test_planned_calls_are_repeats_times_targets(store: EvalStore) -> None:
    base = cfg()
    second = TARGET.model_copy(update={"target_id": "second", "agent_id": "agent_999"})
    config = EvalConfig(
        limits=base.limits,
        thresholds=base.thresholds,
        allowlist=AllowList(entries=[TARGET, second]),
        version=base.version,
    )
    _, summary = create(
        store,
        scenarios=[scenario(id="a", repeat=3), scenario(id="b", repeat=2)],
        target_ids=["staging-agent", "second"],
        config=config,
    )
    assert summary.planned_calls == 10
    assert [tid for tid, _ in summary.targets] == ["staging-agent", "second"]


def test_run_records_code_config_model_and_prompt_versions(
    store: EvalStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_SHA", "abc1234")
    models = {"judge_model": "judge-1", "asr_model": "asr-1", "judge_prompts": "p2"}
    run, _ = create(store, model_versions=models)
    assert store.get_run(run.run_id).versions == {
        "code": "abc1234",
        "config": cfg().version,
        **models,
    }


def test_model_versions_cannot_overwrite_code_or_config(
    store: EvalStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_SHA", "abc1234")
    run, _ = create(store, model_versions={"code": "wrong", "config": "wrong"})
    assert store.get_run(run.run_id).versions == {
        "code": "abc1234",
        "config": cfg().version,
    }


def test_run_records_seeds_and_target_snapshots(store: EvalStore) -> None:
    snapshots = {"staging-agent": {"llm": "model-x", "tts": "voice-y"}}
    run, _ = create(store, seeds={"farmer": 42}, target_snapshots=snapshots)
    saved = store.get_run(run.run_id)
    assert saved.seeds == {"farmer": 42}
    assert saved.target_snapshots == snapshots


def saved_runs(store: EvalStore) -> int:
    return len(store.db["eval_runs"].docs)


def test_production_target_needs_allow_production_and_saves_nothing(
    store: EvalStore,
) -> None:
    config = cfg(production=True)
    with pytest.raises(TargetRefusedError, match="production target"):
        create(store, config=config)
    assert saved_runs(store) == 0
    run, _ = create(store, config=config, allow_production=True)
    assert store.get_run(run.run_id).allow_production is True


def test_unknown_target_is_refused_and_saves_nothing(store: EvalStore) -> None:
    with pytest.raises(TargetRefusedError, match="nope is not on the allow-list"):
        create(store, target_ids=["staging-agent", "nope"])
    assert saved_runs(store) == 0


def test_no_targets_is_refused_and_saves_nothing(store: EvalStore) -> None:
    with pytest.raises(ValueError, match="no targets"):
        create(store, target_ids=[])
    assert saved_runs(store) == 0


def test_no_scenarios_is_refused_and_saves_nothing(store: EvalStore) -> None:
    with pytest.raises(ValueError, match="no scenarios"):
        create(store, scenarios=[])
    assert saved_runs(store) == 0


def test_duplicate_scenario_ids_are_refused_and_save_nothing(store: EvalStore) -> None:
    with pytest.raises(ValueError, match=r"duplicate scenario ids \['a'\]"):
        create(store, scenarios=[scenario(id="a"), scenario(id="a", version=4)])
    assert saved_runs(store) == 0


def running_run_id(store: EvalStore, config: EvalConfig | None = None) -> str:
    run, _ = create(store, config=config or cfg())
    return confirm_run(run.run_id, store, config or cfg()).run_id


def test_finish_run_marks_a_running_run_done(store: EvalStore) -> None:
    run_id = running_run_id(store)
    run = finish_run(run_id, store)
    assert (run.status, run.stop_reason) == ("done", None)
    assert store.get_run(run_id) == run


def test_stop_run_saves_the_reason(store: EvalStore) -> None:
    run_id = running_run_id(store)
    run = stop_run(run_id, store, "stopped by tester@example.com")
    assert (run.status, run.stop_reason) == ("stopped", "stopped by tester@example.com")
    assert store.get_run(run_id) == run


def test_fail_run_saves_the_reason(store: EvalStore) -> None:
    run_id = running_run_id(store)
    run = fail_run(run_id, store, "target API unreachable")
    assert (run.status, run.stop_reason) == ("failed", "target API unreachable")
    assert store.get_run(run_id) == run


@pytest.mark.parametrize("end", [stop_run, fail_run])
@pytest.mark.parametrize("reason", ["", "   "])
def test_a_blank_reason_is_refused(store: EvalStore, end, reason: str) -> None:
    run_id = running_run_id(store)
    with pytest.raises(ValueError, match="needs a reason"):
        end(run_id, store, reason)
    assert store.get_run(run_id).status == "running"


async def place_calls(store: EvalStore, run_id: str, config: EvalConfig, n: int) -> None:
    limiter = CallLimiter(run_id, store, config.limits, InstanceSlots(1))
    for _ in range(n):
        async with limiter.call():
            pass


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "end",
    [finish_run, partial(stop_run, reason="user stop"), partial(fail_run, reason="x")],
    ids=["finish", "stop", "fail"],
)
async def test_a_run_stopped_by_the_call_limit_keeps_its_reason(
    store: EvalStore, end
) -> None:
    config = cfg(max_calls_per_run=1)
    run_id = running_run_id(store, config)
    with pytest.raises(LimitReached):
        await place_calls(store, run_id, config, 2)
    run = end(run_id, store)
    assert (run.status, run.stop_reason) == ("stopped", "max_calls_per_run (1) reached")
    assert store.get_run(run_id) == run


@pytest.mark.parametrize(
    "first", [finish_run, partial(fail_run, reason="boom")], ids=["done", "failed"]
)
def test_a_done_or_failed_run_cannot_be_ended_again(store: EvalStore, first) -> None:
    run_id = running_run_id(store)
    ended = first(run_id, store)
    with pytest.raises(StatusConflict):
        stop_run(run_id, store, "late stop")
    assert store.get_run(run_id) == ended


@pytest.mark.parametrize(
    ("end", "status"), [(stop_run, "stopped"), (fail_run, "failed")]
)
def test_an_unconfirmed_run_can_be_ended_but_not_finished(
    store: EvalStore, end, status: str
) -> None:
    run_id = create(store)[0].run_id
    with pytest.raises(StatusConflict):
        finish_run(run_id, store)
    assert store.get_run(run_id).status == "awaiting_confirmation"
    run = end(run_id, store, "declined at the summary")
    assert (run.status, run.stop_reason) == (status, "declined at the summary")
    with pytest.raises(StatusConflict):
        confirm_run(run_id, store, cfg())


@pytest.mark.asyncio
async def test_done_when_every_version_is_recorded_and_the_call_limit_stops(
    store: EvalStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_SHA", "abc1234")
    config = cfg(max_calls_per_run=2)
    models = {"judge_model": "judge-1", "asr_model": "asr-1", "judge_prompts": "p2"}
    snapshots = {"staging-agent": {"llm": "model-x"}}
    created, summary = create(
        store,
        scenarios=[scenario(repeat=3)],
        config=config,
        model_versions=models,
        seeds={"farmer": 42},
        target_snapshots=snapshots,
    )
    assert summary.over_limit is True
    confirm_run(created.run_id, store, config)

    with pytest.raises(LimitReached):
        await place_calls(store, created.run_id, config, summary.planned_calls)
    finish_run(created.run_id, store)

    run = store.get_run(created.run_id)
    assert (run.status, run.stop_reason) == ("stopped", "max_calls_per_run (2) reached")
    assert run.versions == {"code": "abc1234", "config": config.version, **models}
    assert run.scenario_versions == {"cotton-pink-bollworm-01": "3"}
    assert run.seeds == {"farmer": 42}
    assert run.target_snapshots == snapshots


@pytest.mark.parametrize(
    ("end", "status"), [(stop_run, "stopped"), (fail_run, "failed")]
)
def test_a_confirm_landing_just_before_the_write_does_not_block_the_end(
    store: EvalStore, monkeypatch: pytest.MonkeyPatch, end, status: str
) -> None:
    run_id = create(store)[0].run_id
    real = store.set_run_status

    def confirm_first(run_id, expected, new, stop_reason=None):
        if expected == "awaiting_confirmation" and new != "running":
            confirm_run(run_id, store, cfg())
        real(run_id, expected, new, stop_reason=stop_reason)

    monkeypatch.setattr(store, "set_run_status", confirm_first)
    run = end(run_id, store, "abort")
    assert (run.status, run.stop_reason) == (status, "abort")
    assert store.get_run(run_id) == run


@pytest.mark.asyncio
async def test_a_user_stop_worded_like_the_limit_still_cancels_queued_calls(
    store: EvalStore,
) -> None:
    run_id = running_run_id(store)
    limiter = CallLimiter(run_id, store, cfg().limits, InstanceSlots(1))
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
    run = stop_run(run_id, store, "max_calls_per_run looks too high")
    release.set()
    await first
    with pytest.raises(RunNotRunning):
        await queued
    assert second_ran is False
    assert run.stop_reason == "stop requested: max_calls_per_run looks too high"


def test_every_scenario_version_is_recorded(store: EvalStore) -> None:
    run, _ = create(
        store, scenarios=[scenario(id="a", version=1), scenario(id="b", version=7)]
    )
    assert store.get_run(run.run_id).scenario_versions == {"a": "1", "b": "7"}


def test_kind_and_started_by_are_the_callers(store: EvalStore) -> None:
    run, _ = create(store, kind="load", started_by="other@example.com")
    saved = store.get_run(run.run_id)
    assert (saved.kind, saved.started_by) == ("load", "other@example.com")


def test_a_new_run_has_no_calibration_pass(store: EvalStore) -> None:
    run, _ = create(store)
    assert store.get_run(run.run_id).calibration_passed_at is None


@pytest.mark.parametrize(
    "end",
    [finish_run, partial(stop_run, reason="x"), partial(fail_run, reason="x")],
    ids=["finish", "stop", "fail"],
)
def test_ending_an_unknown_run_is_a_status_conflict(store: EvalStore, end) -> None:
    with pytest.raises(StatusConflict):
        end("run_missing", store)


def test_a_run_removed_right_after_the_write_is_a_conflict(
    store: EvalStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_id = running_run_id(store)
    real = store.set_run_status

    def remove_after(run_id, expected, new, stop_reason=None):
        real(run_id, expected, new, stop_reason=stop_reason)
        store.db["eval_runs"].docs.pop(run_id)

    monkeypatch.setattr(store, "set_run_status", remove_after)
    with pytest.raises(StatusConflict, match="not found"):
        finish_run(run_id, store)
