"""Stress test: 50 concurrent SimulatedCaller calls against one MockTarget."""

from __future__ import annotations

import asyncio

import pytest

from apps.evals.calibration.mock_target import MockBehaviour, MockTarget
from apps.evals.caller.caller_llm import Reply, Said
from apps.evals.caller.place_call import place_call
from apps.evals.caller.simulated import CallerServices, SimulatedCaller
from apps.evals.tests.caller.place_call_helpers import (
    RUN_ID,
    FakeApi,
    SetupOpts,
    assert_saved_files,
    make_setup,
    ws_base,
)
from apps.evals.tests.caller.test_scripted import _speech_spans
from apps.evals.tests.caller.test_scripted_stress import _assert_real_time_pace
from apps.evals.tests.caller.test_simulated import load_sim_scenario, make_thresholds
from apps.evals.tests.caller.voice import voice

pytestmark = pytest.mark.asyncio
_COUNT = 50
_VOICE = voice(0.6)


@pytest.fixture(autouse=True)
def _eval_org(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVAL_ORG_ID", "eval_org")


def _make_tagged(idx: int) -> tuple[CallerServices, list[int]]:
    tag, greet, ans = f"caller-{idx}", f"greet-{idx}", f"ans-{idx}"
    q_line, bye_line = f"q-{tag}", f"bye-{tag}"
    turns = [0]

    async def hear(_pcm: bytes) -> str:
        return greet if turns[0] == 0 else ans

    async def decide(history: list[Said]) -> Reply:
        turns[0] += 1
        if turns[0] == 1:
            assert history == [Said("agent", greet)]
            return Reply(q_line, end=False, goal_met=False)
        assert turns[0] == 2 and history == [
            Said("agent", greet),
            Said("caller", q_line),
            Said("agent", ans),
        ]
        return Reply(bye_line, end=True, goal_met=True)

    async def speak(text: str) -> bytes:
        assert tag in text
        return _VOICE

    return CallerServices(hear=hear, decide=decide, speak=speak), turns


async def test_fifty_simulated_callers_keep_pace_and_isolation() -> None:
    scenario, thresholds = load_sim_scenario(max_duration_s=20.0), make_thresholds()
    tagged = [_make_tagged(i) for i in range(_COUNT)]
    callers = await asyncio.gather(
        *(
            SimulatedCaller.prepare(scenario, thresholds=thresholds, services=services)
            for services, _ in tagged
        )
    )
    beh = MockBehaviour(greeting=voice(0.6), reply=voice(0.6), reply_delays_s=(0.3,), pace=2.0)
    opts = SetupOpts(
        api=FakeApi(call_id=None),
        max_calls_per_run=_COUNT,
        max_parallel_calls=_COUNT,
        greeting_timeout_s=5.0,
    )
    async with MockTarget(behaviour=beh) as mock:
        target, setup, _ = make_setup(ws_base(mock), opts)
        results = await asyncio.gather(
            *(place_call(scenario, target, RUN_ID, "clean", _COUNT, caller=c, setup=setup) for c in callers)
        )
    assert len({r.call_ref for r in results}) == _COUNT
    assert len(setup.store.list_calls(RUN_ID)) == _COUNT
    assert len(mock.calls) == _COUNT
    assert all(turns[0] == 2 for _, turns in tagged)
    for res in results:
        assert (res.status, res.end_reason) == ("valid", "caller_ended")
        assert_saved_files(setup.store, res, simulated=True)
        frames = setup.store.get_file(res.files["frames.jsonl"])
        assert len(_speech_spans(frames)) == 2
        _assert_real_time_pace(frames)
