"""Tests for placing one test call against a target agent."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

import pytest

from apps.evals.calibration.mock_target import MockBehaviour, MockTarget, tone
from apps.evals.caller.place_call import Caller, CallSetup, place_call
from apps.evals.common.safety import TargetRefusedError
from apps.evals.common.target_client import TargetAuthError
from apps.evals.contracts import Target, TestCall
from apps.evals.tests.caller.place_call_helpers import (
    RUN_ID,
    FakeApi,
    SetupOpts,
    SilentCaller,
    load_scenario,
    make_setup,
    make_target,
    ws_base,
)
from apps.evals.tests.common.test_target_client import CALL_ID

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _eval_org(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVAL_ORG_ID", "eval_org")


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
