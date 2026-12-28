"""Tests for placing one test call against a target agent."""

from __future__ import annotations

import asyncio
import itertools
import time
from typing import Any
from urllib.parse import quote

import pytest
from loguru import logger

from apps.evals.calibration.mock_target import MockBehaviour, MockTarget, tone
from apps.evals.caller.place_call import place_call
from apps.evals.common.safety import (
    InstanceSlots,
    LimitReached,
    RunNotRunning,
    TargetRefusedError,
)
from apps.evals.common.target_client import TargetAuthError
from apps.evals.tests.caller.place_call_helpers import (
    EXPECTED_FILES,
    GREETING_TIMEOUT_S,
    RUN_ID,
    FailingS3,
    FakeApi,
    HangingCaller,
    InvalidCase,
    RaisingCaller,
    SetupOpts,
    SilentCaller,
    SlowS3,
    TrackingMockTarget,
    ValidCase,
    assert_three_files,
    invalid_case_api,
    invalid_case_caller,
    invalid_case_server,
    load_scenario,
    make_setup,
    make_target,
    unused_ws_base,
    valid_case_server,
    wait_until,
    ws_base,
)
from apps.evals.tests.common.test_target_client import CALL_ID, TOKEN

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _eval_org(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVAL_ORG_ID", "eval_org")


@pytest.fixture
def logs() -> Any:
    lines: list[str] = []
    sink = logger.add(lines.append, level="DEBUG")
    yield lines
    logger.remove(sink)


@pytest.mark.parametrize(
    "case",
    [
        ValidCase("scenario_end", "scenario_end", frames=8),
        ValidCase(
            "farmer_gave_up", "farmer_gave_up", frames=8, caller_reason="farmer_gave_up"
        ),
        ValidCase("bot_ended", "bot_ended"),
        ValidCase("close_1011", "error"),
        ValidCase("drop_tcp", "error"),
        ValidCase("timeout", "timeout", max_duration_s=0.25),
    ],
    ids=lambda c: c.kind,
)
async def test_valid_ends(case: ValidCase) -> None:
    scenario = load_scenario(max_duration_s=case.max_duration_s)
    async with valid_case_server(case.kind) as url:
        target, setup, _ = make_setup(url)
        result = await place_call(
            scenario,
            target,
            RUN_ID,
            "background_noise",
            4,
            caller=SilentCaller(frames=case.frames, reason=case.caller_reason),
            setup=setup,
        )
    assert result == setup.store.get_call(result.call_ref)
    assert setup.store.list_calls(RUN_ID) == [result]
    assert (result.end_reason, result.status) == (case.want_reason, "valid")
    assert (result.call_id, result.run_id, result.target_id) == (
        CALL_ID,
        RUN_ID,
        target.target_id,
    )
    assert (
        result.scenario_id,
        result.scenario_version,
        result.caller_mode,
        result.condition,
        result.concurrency_level,
    ) == (
        scenario.id,
        str(scenario.version),
        scenario.caller_mode,
        "background_noise",
        4,
    )
    assert_three_files(setup.store, result)
    assert len(setup.store.get_file(result.files["frames.jsonl"])) > 0


@pytest.mark.parametrize(
    "case",
    [
        InvalidCase("silent_bot", True),
        InvalidCase("close_1000_early", True),
        InvalidCase("close_1011_early", True),
        InvalidCase("all_zero", True),
        InvalidCase("talk_early", True),
        InvalidCase("nonsense_reason", True),
        InvalidCase("connect_refused", False),
        InvalidCase("register_500", False, want_call_id=None),
        InvalidCase("call_check_500", False),
        InvalidCase("call_check_404", False),
        InvalidCase("wrong_agent", False),
        InvalidCase("not_web", False),
        InvalidCase("caller_raises", True),
        InvalidCase("wrong_rate", True),
    ],
    ids=lambda c: c.kind,
)
async def test_invalid_ends(case: InvalidCase) -> None:
    scenario = load_scenario(max_duration_s=5.0)
    async with invalid_case_server(case.kind) as (url, calls):
        target, setup, _ = make_setup(url, SetupOpts(api=invalid_case_api(case.kind)))
        result = await place_call(
            scenario,
            target,
            RUN_ID,
            "clean",
            None,
            caller=invalid_case_caller(case.kind),
            setup=setup,
        )
    assert result == setup.store.get_call(result.call_ref)
    assert setup.store.list_calls(RUN_ID) == [result]
    assert (result.end_reason, result.status, result.call_id) == (
        "error",
        "invalid",
        case.want_call_id,
    )
    if case.connected:
        assert_three_files(setup.store, result)
        return
    assert result.files == {}
    assert calls == []


@pytest.mark.parametrize(
    ("kind", "exc_type"),
    [
        ("telephony", TargetRefusedError),
        ("not_in_run", TargetRefusedError),
        ("unauthorized", TargetAuthError),
    ],
)
async def test_target_refusals_and_auth_error_propagate(
    kind: str, exc_type: type[Exception]
) -> None:
    api = FakeApi(
        agent_status=401 if kind == "unauthorized" else 200,
        agent_patch={"agent_category": "telephony"} if kind == "telephony" else {},
    )
    async with MockTarget(behaviour=MockBehaviour(greeting=tone(0.1))) as mock:
        other = make_target(ws_base(mock), target_id="other-agent")
        run_targets = [other] if kind == "not_in_run" else None
        target, setup, _ = make_setup(
            ws_base(mock), SetupOpts(api=api, run_targets=run_targets)
        )
        with pytest.raises(exc_type):
            await place_call(
                load_scenario(),
                target,
                RUN_ID,
                "clean",
                None,
                caller=SilentCaller(),
                setup=setup,
            )
    assert not any(r.url.path == "/api/v1/calls/web" for r in api.requests)
    assert mock.calls == []
    assert setup.store.list_calls(RUN_ID) == []


async def test_register_401_raises_target_auth_error() -> None:
    api = FakeApi(register_status=401)
    async with MockTarget(behaviour=MockBehaviour(greeting=tone(0.1))) as mock:
        target, setup, _ = make_setup(ws_base(mock), SetupOpts(api=api))
        with pytest.raises(TargetAuthError):
            await place_call(
                load_scenario(),
                target,
                RUN_ID,
                "clean",
                None,
                caller=SilentCaller(),
                setup=setup,
            )
    assert mock.calls == []
    assert setup.store.list_calls(RUN_ID) == []


async def test_target_argument_only_uses_target_id() -> None:
    async with MockTarget(behaviour=MockBehaviour(greeting=tone(0.1))) as mock:
        target, setup, _ = make_setup(ws_base(mock))
        spoofed = target.model_copy(
            update={
                "runtime_ws_base": "wss://evil.example.com",
                "api_base_url": "https://evil.example.com",
                "org_id": "evil_org",
                "agent_id": "evil_agent",
            }
        )
        result = await place_call(
            load_scenario(),
            spoofed,
            RUN_ID,
            "clean",
            None,
            caller=SilentCaller(frames=6),
            setup=setup,
        )
    assert result.status == "valid"
    assert len(mock.calls) == 1
    assert mock.calls[0].path == f"/agent/org_123/agent_456?call_id={CALL_ID}"


async def test_org_and_agent_ids_quoted_in_ws_path() -> None:
    org_id = "org/1?a b"
    agent_id = "agent/2?c d"
    api = FakeApi(
        agent_patch={"org_id": org_id, "agent_id": agent_id},
        call_patch={"agent_id": agent_id},
    )
    async with MockTarget(behaviour=MockBehaviour(greeting=tone(0.1))) as mock:
        custom_target = make_target(ws_base(mock), org_id=org_id, agent_id=agent_id)
        target, setup, _ = make_setup(
            ws_base(mock), SetupOpts(api=api, target=custom_target)
        )
        result = await place_call(
            load_scenario(),
            target,
            RUN_ID,
            "clean",
            None,
            caller=SilentCaller(frames=6),
            setup=setup,
        )
    assert result.status == "valid"
    assert len(mock.calls) == 1
    want = (
        f"/agent/{quote(org_id, safe='')}/{quote(agent_id, safe='')}?call_id={CALL_ID}"
    )
    assert mock.calls[0].path == want


@pytest.mark.parametrize(
    ("kind", "exc_type"),
    [("stopped", RunNotRunning), ("limit_reached", LimitReached)],
)
async def test_limiter_refusals_do_nothing(
    kind: str, exc_type: type[Exception]
) -> None:
    async with MockTarget(behaviour=MockBehaviour(greeting=tone(0.1))) as mock:
        target, setup, api = make_setup(ws_base(mock), SetupOpts(max_calls_per_run=1))
        if kind == "stopped":
            setup.store.set_run_status(RUN_ID, "running", "stopped", stop_reason="user")
        else:
            assert setup.store.claim_call(RUN_ID, 1) is True
        with pytest.raises(exc_type):
            await place_call(
                load_scenario(),
                target,
                RUN_ID,
                "clean",
                None,
                caller=SilentCaller(),
                setup=setup,
            )
    assert api.requests == []
    assert mock.calls == []
    assert setup.store.list_calls(RUN_ID) == []


async def test_bot_hangup_while_sending_is_bot_ended_repeated() -> None:
    scenario = load_scenario(max_duration_s=5.0)
    async with MockTarget(
        hang_up_after=5, behaviour=MockBehaviour(greeting=tone(0.1))
    ) as mock:
        target, setup, _ = make_setup(
            ws_base(mock), SetupOpts(api=FakeApi(call_id=None))
        )
        results = await asyncio.gather(
            *(
                place_call(
                    scenario,
                    target,
                    RUN_ID,
                    "clean",
                    10,
                    caller=SilentCaller(frames=None),
                    setup=setup,
                )
                for _ in range(10)
            )
        )
    assert [(r.end_reason, r.status) for r in results] == [("bot_ended", "valid")] * 10


async def test_bot_hangup_cancels_silent_caller() -> None:
    caller = HangingCaller()
    behaviour = MockBehaviour(greeting=tone(0.1), hang_up_after_s=0.1)
    async with MockTarget(behaviour=behaviour) as mock:
        target, setup, _ = make_setup(ws_base(mock))
        result = await place_call(
            load_scenario(max_duration_s=5.0),
            target,
            RUN_ID,
            "clean",
            None,
            caller=caller,
            setup=setup,
        )
    assert (result.end_reason, result.status) == ("bot_ended", "valid")
    assert caller.cancelled is True


@pytest.mark.parametrize(
    ("delay_s", "want", "limit_elapsed_s"),
    [
        (0.2, ("scenario_end", "valid"), None),
        (0.6, ("error", "invalid"), 0.6),
    ],
    ids=["within_limit", "past_limit"],
)
async def test_late_greeting(
    delay_s: float,
    want: tuple[str, str],
    limit_elapsed_s: float | None,
) -> None:
    behaviour = MockBehaviour(greeting=tone(0.1), greeting_delay_s=delay_s)
    caller: Any = (
        SilentCaller(frames=20) if limit_elapsed_s is None else HangingCaller()
    )
    async with MockTarget(behaviour=behaviour) as mock:
        target, setup, _ = make_setup(
            ws_base(mock), SetupOpts(greeting_timeout_s=GREETING_TIMEOUT_S)
        )
        t0 = time.monotonic()
        result = await place_call(
            load_scenario(max_duration_s=5.0),
            target,
            RUN_ID,
            "clean",
            None,
            caller=caller,
            setup=setup,
        )
        elapsed = time.monotonic() - t0
    assert (result.end_reason, result.status) == want
    if limit_elapsed_s is not None:
        assert elapsed < limit_elapsed_s


async def test_slow_upload_does_not_disturb_other_call_pace() -> None:
    scenario = load_scenario(max_duration_s=5.0)
    fast_caller = SilentCaller(frames=4, reason="scenario_end")
    paced_caller = SilentCaller(frames=35, reason="scenario_end")
    async with MockTarget(behaviour=MockBehaviour(greeting=tone(0.1))) as mock:
        target, setup, _ = make_setup(
            ws_base(mock), SetupOpts(api=FakeApi(call_id=None), s3=SlowS3(0.4))
        )
        res_a, res_b = await asyncio.gather(
            place_call(
                scenario, target, RUN_ID, "clean", 2, caller=fast_caller, setup=setup
            ),
            place_call(
                scenario, target, RUN_ID, "clean", 2, caller=paced_caller, setup=setup
            ),
        )
    assert (res_a.status, res_b.status) == ("valid", "valid")
    gaps = [b - a for a, b in itertools.pairwise(paced_caller.sent_times)]
    assert max(gaps) < 0.15


@pytest.mark.parametrize(
    ("fail_suffix", "want_files"),
    [
        (None, set()),
        ("bot_track.wav", {"caller_track.wav", "frames.jsonl"}),
    ],
    ids=["all_fail", "bot_track_fails"],
)
async def test_upload_failure_keeps_end_reason_and_saves_invalid(
    fail_suffix: str | None, want_files: set[str]
) -> None:
    async with MockTarget(behaviour=MockBehaviour(greeting=tone(0.1))) as mock:
        target, setup, _ = make_setup(
            ws_base(mock), SetupOpts(s3=FailingS3(fail_suffix))
        )
        result = await place_call(
            load_scenario(),
            target,
            RUN_ID,
            "clean",
            None,
            caller=SilentCaller(frames=6, reason="scenario_end"),
            setup=setup,
        )
    assert (result.end_reason, result.status) == ("scenario_end", "invalid")
    assert setup.store.get_call(result.call_ref) == result
    assert set(result.files) == want_files
    for uri in result.files.values():
        assert len(setup.store.get_file(uri)) > 0


async def test_slot_held_until_call_is_saved() -> None:
    saved_on_connect: list[int] = []
    setup_ref: list[Any] = []
    mock = TrackingMockTarget(
        behaviour=MockBehaviour(greeting=tone(0.1)),
        on_connect_hook=lambda: saved_on_connect.append(
            len(setup_ref[0].store.list_calls(RUN_ID))
        ),
    )
    async with mock:
        target, setup, _ = make_setup(
            ws_base(mock),
            SetupOpts(
                api=FakeApi(call_id=None),
                s3=SlowS3(0.1),
                slots=InstanceSlots(1),
                max_parallel_calls=1,
            ),
        )
        setup_ref.append(setup)
        res_a, res_b = await asyncio.gather(
            place_call(
                load_scenario(),
                target,
                RUN_ID,
                "clean",
                1,
                caller=SilentCaller(frames=4),
                setup=setup,
            ),
            place_call(
                load_scenario(),
                target,
                RUN_ID,
                "clean",
                1,
                caller=SilentCaller(frames=4),
                setup=setup,
            ),
        )
    assert mock.max_active == 1
    assert saved_on_connect == [0, 1]
    assert (res_a.status, res_b.status) == ("valid", "valid")


async def test_cancelling_place_call_closes_frees_slot_and_leaves_no_tasks() -> None:
    started = asyncio.Event()
    async with MockTarget(behaviour=MockBehaviour(greeting=tone(0.1))) as mock:
        before = asyncio.all_tasks()
        target, setup, _ = make_setup(
            ws_base(mock),
            SetupOpts(
                api=FakeApi(call_id=None),
                slots=InstanceSlots(1),
                max_parallel_calls=1,
            ),
        )
        task = asyncio.create_task(
            place_call(
                load_scenario(),
                target,
                RUN_ID,
                "clean",
                1,
                caller=SilentCaller(frames=None, started=started),
                setup=setup,
            )
        )
        await asyncio.wait_for(started.wait(), timeout=2.0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert mock._server is not None
        assert await wait_until(lambda: not mock._server.connections)
        second = await asyncio.wait_for(
            place_call(
                load_scenario(),
                target,
                RUN_ID,
                "clean",
                1,
                caller=SilentCaller(frames=4),
                setup=setup,
            ),
            timeout=2.0,
        )
        assert second.status == "valid"
        assert await wait_until(lambda: asyncio.all_tasks() == before)


async def test_fifty_calls_at_once() -> None:
    scenario = load_scenario(max_duration_s=10.0)
    async with MockTarget(behaviour=MockBehaviour(greeting=tone(0.1))) as mock:
        target, setup, _ = make_setup(
            ws_base(mock),
            SetupOpts(
                api=FakeApi(call_id=None),
                max_calls_per_run=50,
                max_parallel_calls=50,
            ),
        )
        results = await asyncio.gather(
            *(
                place_call(
                    scenario,
                    target,
                    RUN_ID,
                    "clean",
                    50,
                    caller=SilentCaller(frames=4),
                    setup=setup,
                )
                for _ in range(50)
            )
        )
    assert len({r.call_ref for r in results}) == 50
    assert all(r.status == "valid" and set(r.files) == EXPECTED_FILES for r in results)
    assert len(setup.store.list_calls(RUN_ID)) == 50


@pytest.mark.parametrize("good", [True, False], ids=["good", "failed_connect"])
async def test_token_never_leaks(good: bool, logs: list[str]) -> None:
    async with MockTarget(behaviour=MockBehaviour(greeting=tone(0.1))) as mock:
        url = ws_base(mock) if good else unused_ws_base()
        target, setup, _ = make_setup(url)
        result = await place_call(
            load_scenario(),
            target,
            RUN_ID,
            "clean",
            None,
            caller=SilentCaller(frames=6),
            setup=setup,
        )
    assert TOKEN not in "\n".join(logs)
    assert TOKEN not in result.model_dump_json()
    for uri in result.files.values():
        assert TOKEN.encode("utf-8") not in setup.store.get_file(uri)


async def test_caller_error_logs_class_and_ref_without_token(logs: list[str]) -> None:
    async with MockTarget(behaviour=MockBehaviour(greeting=tone(0.1))) as mock:
        target, setup, _ = make_setup(ws_base(mock))
        result = await place_call(
            load_scenario(),
            target,
            RUN_ID,
            "clean",
            None,
            caller=RaisingCaller(RuntimeError(f"boom {TOKEN}")),
            setup=setup,
        )
    assert (result.end_reason, result.status) == ("error", "invalid")
    joined = "\n".join(logs)
    assert TOKEN not in joined
    assert "RuntimeError" in joined
    assert result.call_ref in joined


async def test_call_length_timeout_and_cancels_hanging_talk() -> None:
    limit_s = 0.4
    caller = HangingCaller()
    async with MockTarget(behaviour=MockBehaviour(greeting=tone(0.1))) as mock:
        target, setup, _ = make_setup(ws_base(mock))
        t0 = time.monotonic()
        result = await place_call(
            load_scenario(max_duration_s=limit_s),
            target,
            RUN_ID,
            "clean",
            None,
            caller=caller,
            setup=setup,
        )
        elapsed = time.monotonic() - t0
    assert (result.end_reason, result.status) == ("timeout", "valid")
    assert abs(elapsed - limit_s) < 0.3
    assert caller.cancelled is True
