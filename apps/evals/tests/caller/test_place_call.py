"""Tests for placing one test call against a target agent."""

from __future__ import annotations

import asyncio
import gc
import itertools
import re
import time
from typing import Any
from urllib.parse import quote

import pytest
from loguru import logger

from apps.evals.calibration.mock_target import MockBehaviour, MockTarget, tone
from apps.evals.caller.client import CallConnection
from apps.evals.caller.place_call import Caller, CallSetup, place_call
from apps.evals.caller.recorder import Recorder
from apps.evals.caller.services import ServiceFailed
from apps.evals.common.safety import (
    InstanceSlots,
    LimitReached,
    RunNotRunning,
    TargetRefusedError,
)
from apps.evals.common.target_client import TargetAuthError
from apps.evals.contracts import Target, TestCall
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


async def _place(
    target: Target,
    setup: CallSetup,
    caller: Caller,
    **options: Any,
) -> TestCall:
    scenario = options.get("scenario")
    return await place_call(
        load_scenario() if scenario is None else scenario,
        target,
        RUN_ID,
        options.get("condition", "clean"),
        options.get("concurrency_level"),
        caller=caller,
        setup=setup,
    )


@pytest.mark.parametrize(
    "case",
    [
        ValidCase("scenario_end", "scenario_end", frames=8),
        ValidCase(
            "caller_ended", "caller_ended", frames=8, caller_reason="caller_ended"
        ),
        ValidCase("max_turns", "max_turns", frames=8, caller_reason="max_turns"),
        ValidCase("bot_ended", "bot_ended"),
        ValidCase("close_1011", "error", want_error="connection closed, code 1011"),
        ValidCase("drop_tcp", "error", want_error="connection closed, code 1006"),
        ValidCase("timeout", "timeout", max_duration_s=0.25),
    ],
    ids=lambda c: c.kind,
)
async def test_valid_ends(case: ValidCase) -> None:
    scenario = load_scenario(max_duration_s=case.max_duration_s)
    async with valid_case_server(case.kind) as url:
        target, setup, _ = make_setup(url)
        result = await _place(
            target,
            setup,
            SilentCaller(frames=case.frames, reason=case.caller_reason),
            scenario=scenario,
            condition="background_noise",
            concurrency_level=4,
        )
    assert result == setup.store.get_call(result.call_ref)
    assert setup.store.list_calls(RUN_ID) == [result]
    assert (result.end_reason, result.status, result.error) == (
        case.want_reason,
        "valid",
        case.want_error,
    )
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
        InvalidCase("silent_bot", True, f"no greeting within {GREETING_TIMEOUT_S:g} s"),
        InvalidCase("close_1000_early", True, "closed before the greeting, code 1000"),
        InvalidCase("close_1011_early", True, "closed before the greeting, code 1011"),
        InvalidCase("all_zero", True, f"no greeting within {GREETING_TIMEOUT_S:g} s"),
        InvalidCase("talk_early", True, "caller finished before the greeting"),
        InvalidCase("nonsense_reason", True, "caller returned an unknown end reason"),
        InvalidCase("farmer_gave_up", True, "caller returned an unknown end reason"),
        InvalidCase("connect_refused", False, "could not connect"),
        InvalidCase(
            "register_500", False, "POST /calls/web failed: 500", want_call_id=None
        ),
        InvalidCase("call_check_500", False, "GET /calls/{call_id} failed: 500"),
        InvalidCase("call_check_404", False, "GET /calls/{call_id} failed: 404"),
        InvalidCase(
            "wrong_agent", False, "registered call agent_id does not match target"
        ),
        InvalidCase("not_web", False, "registered call is not a web call"),
        InvalidCase(
            "caller_raises",
            True,
            re.compile(r"^RuntimeError at place_call_helpers\.py:\d+$"),
        ),
        InvalidCase(
            "wrong_rate", True, re.compile(r"^ValueError at recorder\.py:\d+$")
        ),
    ],
    ids=lambda c: c.kind,
)
async def test_invalid_ends(case: InvalidCase) -> None:
    scenario = load_scenario(max_duration_s=5.0)
    async with invalid_case_server(case.kind) as (url, calls):
        target, setup, _ = make_setup(url, SetupOpts(api=invalid_case_api(case.kind)))
        result = await _place(
            target, setup, invalid_case_caller(case.kind), scenario=scenario
        )
    assert result == setup.store.get_call(result.call_ref)
    assert setup.store.list_calls(RUN_ID) == [result]
    assert (result.end_reason, result.status, result.call_id) == (
        "error",
        "invalid",
        case.want_call_id,
    )
    if isinstance(case.want_error, re.Pattern):
        assert result.error is not None and re.fullmatch(case.want_error, result.error)
    else:
        assert result.error == case.want_error
    if case.connected:
        assert_three_files(setup.store, result)
        return
    assert result.files == {}
    assert calls == []


async def test_caller_cancelled_saves_invalid_error() -> None:
    class SelfCancellingCaller:
        async def talk(self, connection: Any, recorder: Any) -> str:
            await asyncio.sleep(0.2)
            inner = asyncio.create_task(asyncio.sleep(10))
            inner.cancel()
            await inner
            return "scenario_end"

    async with MockTarget(behaviour=MockBehaviour(greeting=tone(0.1))) as mock:
        target, setup, _ = make_setup(ws_base(mock))
        result = await _place(target, setup, SelfCancellingCaller())
    assert result == setup.store.get_call(result.call_ref)
    assert (result.end_reason, result.status, result.error) == (
        "error",
        "invalid",
        "caller task was cancelled",
    )


@pytest.mark.parametrize("reason", ["error", "timeout", "bot_ended"])
async def test_caller_non_caller_end_reason_saves_invalid_error(reason: str) -> None:
    async with MockTarget(behaviour=MockBehaviour(greeting=tone(0.1))) as mock:
        target, setup, _ = make_setup(ws_base(mock))
        result = await _place(target, setup, SilentCaller(frames=12, reason=reason))
    assert result == setup.store.get_call(result.call_ref)
    assert (result.end_reason, result.status, result.error) == (
        "error",
        "invalid",
        f"caller reported {reason}",
    )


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
            await _place(target, setup, SilentCaller())
    assert not any(r.url.path == "/api/v1/calls/web" for r in api.requests)
    assert mock.calls == []
    assert setup.store.list_calls(RUN_ID) == []


async def test_register_401_raises_target_auth_error() -> None:
    api = FakeApi(register_status=401)
    async with MockTarget(behaviour=MockBehaviour(greeting=tone(0.1))) as mock:
        target, setup, _ = make_setup(ws_base(mock), SetupOpts(api=api))
        with pytest.raises(TargetAuthError):
            await _place(target, setup, SilentCaller())
    assert mock.calls == []
    assert setup.store.list_calls(RUN_ID) == []


async def test_timeout_detaches_slow_caller_cleanup_without_unhandled_error() -> None:
    class SlowCleanupCaller:
        async def talk(self, connection: CallConnection, recorder: Recorder) -> str:
            try:
                await asyncio.Event().wait()
            finally:
                try:
                    await asyncio.sleep(6)
                finally:
                    raise RuntimeError("cleanup boom secret-xyz")
            return "scenario_end"

    loop = asyncio.get_running_loop()
    loop_errors: list[dict[str, Any]] = []
    previous_handler = loop.get_exception_handler()
    loop.set_exception_handler(lambda _loop, ctx: loop_errors.append(ctx))
    before = set(asyncio.all_tasks())
    try:
        async with MockTarget(behaviour=MockBehaviour(greeting=tone(0.1))) as mock:
            target, setup, _ = make_setup(
                ws_base(mock), SetupOpts(max_parallel_calls=1)
            )
            started = time.monotonic()
            result = await _place(
                target,
                setup,
                SlowCleanupCaller(),
                scenario=load_scenario(max_duration_s=0.5),
            )
            elapsed = time.monotonic() - started
            second = await asyncio.wait_for(
                _place(target, setup, SilentCaller(frames=6)), timeout=2.0
            )
    finally:
        leftover = [t for t in asyncio.all_tasks() if t not in before]
        if leftover:
            for task in leftover:
                task.cancel()
            await asyncio.wait(leftover)
            del task
        del leftover
        await asyncio.sleep(0)
        gc.collect()
        loop.set_exception_handler(previous_handler)

    assert elapsed < 4.0
    assert result.end_reason == "timeout"
    assert result.status == "valid"
    assert setup.store.get_call(result.call_ref) == result
    assert second.status == "valid"
    assert loop_errors == []


async def test_save_call_does_not_block_event_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with MockTarget(behaviour=MockBehaviour(greeting=tone(0.1))) as mock:
        target, setup, _ = make_setup(ws_base(mock))
        real_save = setup.store.save_call

        def slow_save(record: TestCall) -> None:
            time.sleep(0.4)
            real_save(record)

        monkeypatch.setattr(setup.store, "save_call", slow_save)

        ticks: list[float] = []
        stop = asyncio.Event()

        async def ticker() -> None:
            while not stop.is_set():
                ticks.append(time.monotonic())
                await asyncio.sleep(0.02)

        ticker_task = asyncio.create_task(ticker())
        try:
            result = await _place(target, setup, SilentCaller(frames=6))
            ticks.append(time.monotonic())
        finally:
            stop.set()
            await ticker_task

    gaps = [b - a for a, b in itertools.pairwise(ticks)]
    assert gaps
    assert max(gaps) < 0.2
    assert setup.store.get_call(result.call_ref) == result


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
        result = await _place(spoofed, setup, SilentCaller(frames=6))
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
        result = await _place(target, setup, SilentCaller(frames=6))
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
            await _place(target, setup, SilentCaller())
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
                _place(
                    target,
                    setup,
                    SilentCaller(frames=None),
                    scenario=scenario,
                    concurrency_level=10,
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
        result = await _place(
            target, setup, caller, scenario=load_scenario(max_duration_s=5.0)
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
        result = await _place(
            target, setup, caller, scenario=load_scenario(max_duration_s=5.0)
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
            _place(target, setup, fast_caller, scenario=scenario, concurrency_level=2),
            _place(target, setup, paced_caller, scenario=scenario, concurrency_level=2),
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
        result = await _place(
            target, setup, SilentCaller(frames=6, reason="scenario_end")
        )
    assert (result.end_reason, result.status, result.error) == (
        "scenario_end",
        "invalid",
        "recording not saved: OSError",
    )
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
            _place(target, setup, SilentCaller(frames=4), concurrency_level=1),
            _place(target, setup, SilentCaller(frames=4), concurrency_level=1),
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
            _place(
                target,
                setup,
                SilentCaller(frames=None, started=started),
                concurrency_level=1,
            )
        )
        await asyncio.wait_for(started.wait(), timeout=2.0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert mock._server is not None
        assert await wait_until(lambda: not mock._server.connections)
        second = await asyncio.wait_for(
            _place(target, setup, SilentCaller(frames=4), concurrency_level=1),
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
                _place(
                    target,
                    setup,
                    SilentCaller(frames=4),
                    scenario=scenario,
                    concurrency_level=50,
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
        result = await _place(target, setup, SilentCaller(frames=6))
    assert TOKEN not in "\n".join(logs)
    assert TOKEN not in result.model_dump_json()
    for uri in result.files.values():
        assert TOKEN.encode("utf-8") not in setup.store.get_file(uri)


async def test_caller_error_logs_class_and_ref_without_token(logs: list[str]) -> None:
    async with MockTarget(behaviour=MockBehaviour(greeting=tone(0.1))) as mock:
        target, setup, _ = make_setup(ws_base(mock))
        result = await _place(
            target, setup, RaisingCaller(RuntimeError(f"boom {TOKEN}"))
        )
    assert (result.end_reason, result.status) == ("error", "invalid")
    assert result.error is not None
    assert TOKEN not in result.model_dump_json()
    assert "boom" not in result.error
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
        result = await _place(
            target, setup, caller, scenario=load_scenario(max_duration_s=limit_s)
        )
        elapsed = time.monotonic() - t0
    assert (result.end_reason, result.status) == ("timeout", "valid")
    assert abs(elapsed - limit_s) < 0.3
    assert caller.cancelled is True


async def test_broken_call_with_upload_failure_joins_errors() -> None:
    async with valid_case_server("close_1011") as url:
        target, setup, _ = make_setup(url, SetupOpts(s3=FailingS3()))
        result = await _place(target, setup, SilentCaller(frames=None))
    assert (result.end_reason, result.status) == ("error", "invalid")
    assert result.error == "connection closed, code 1011; recording not saved: OSError"


async def test_no_greeting_uses_shorter_call_length_limit() -> None:
    async with MockTarget(behaviour=MockBehaviour()) as mock:
        target, setup, _ = make_setup(
            ws_base(mock), SetupOpts(greeting_timeout_s=GREETING_TIMEOUT_S)
        )
        result = await _place(
            target, setup, HangingCaller(), scenario=load_scenario(max_duration_s=0.2)
        )
    assert (result.end_reason, result.status, result.error) == (
        "error",
        "invalid",
        "no greeting within 0.2 s",
    )


async def test_service_failed_error_text_preserved() -> None:
    msg = "OpenAI gave no usable reply"
    async with MockTarget(behaviour=MockBehaviour(greeting=tone(0.1))) as mock:
        target, setup, _ = make_setup(ws_base(mock))
        result = await _place(target, setup, RaisingCaller(ServiceFailed(msg)))
    assert (result.end_reason, result.status, result.error) == (
        "error",
        "invalid",
        msg,
    )
