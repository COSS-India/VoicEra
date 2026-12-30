"""Tests for SimulatedCaller through real place_call and MockTarget."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import pytest
import yaml

from apps.evals.calibration.mock_target import MockBehaviour, MockTarget
from apps.evals.caller.caller_llm import Reply, Said
from apps.evals.caller.place_call import CallSetup, place_call
from apps.evals.caller.services import ServiceFailed
from apps.evals.caller.simulated import CallerServices, SimulatedCaller
from apps.evals.common.config import Thresholds, load_config
from apps.evals.contracts import Scenario, TestCall
from apps.evals.tests.caller.place_call_helpers import (
    RATE,
    RUN_ID,
    SetupOpts,
    assert_three_files,
    load_scenario,
    make_setup,
    ws_base,
)
from apps.evals.tests.caller.test_scripted import _is_loud, _speech_spans
from apps.evals.tests.caller.test_scripted_stress import (
    _assert_real_time_pace,
    _sent_audio_lines,
)
from apps.evals.tests.caller.voice import voice
from apps.evals.tests.common.test_storage import FIXTURES

pytestmark = pytest.mark.asyncio
_VOICE = voice(0.6)


@pytest.fixture(autouse=True)
def _eval_org(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVAL_ORG_ID", "eval_org")


def load_sim_scenario(name: str = "scenario_simulated.yaml", **updates: Any) -> Scenario:
    base = yaml.safe_load((FIXTURES / name).read_text(encoding="utf-8"))
    scenario = Scenario.model_validate(base)
    return scenario.model_copy(update=updates) if updates else scenario


def make_thresholds(
    *, max_turns: int = 6, no_answer_s: float = 3.0, stop_gap_s: float = 0.5
) -> Thresholds:
    base = load_config().thresholds
    return base.model_copy(
        update={
            "calls": base.calls.model_copy(update={"farmer_max_turns": max_turns}),
            "caller": base.caller.model_copy(
                update={"bot_stop_gap_s": stop_gap_s, "use_turn_model": False}
            ),
            "simulated_caller": base.simulated_caller.model_copy(
                update={"no_answer_s": no_answer_s}
            ),
        }
    )


@dataclass
class _Fakes:
    transcripts: Sequence[str] = ("नमस्कार",)
    replies: Sequence[Reply] = (Reply("धन्यवाद", end=True, goal_met=True),)
    speak_pcm: bytes = _VOICE
    delays: tuple[float, float, float] = (0.0, 0.0, 0.0)
    errors: dict[str, Exception] = field(default_factory=dict)
    block_decide: bool = False
    heard: list[bytes] = field(default_factory=list)
    histories: list[list[Said]] = field(default_factory=list)
    spoken: list[str] = field(default_factory=list)
    decide_cancelled: bool = False

    async def hear(self, pcm: bytes) -> str:
        idx = len(self.heard)
        self.heard.append(pcm)
        if self.delays[0]:
            await asyncio.sleep(self.delays[0])
        if "hear" in self.errors:
            raise self.errors["hear"]
        return self.transcripts[min(idx, len(self.transcripts) - 1)]

    async def decide(self, history: list[Said]) -> Reply:
        idx = len(self.histories)
        self.histories.append(list(history))
        try:
            if self.block_decide:
                await asyncio.Event().wait()
            if self.delays[1]:
                await asyncio.sleep(self.delays[1])
        except asyncio.CancelledError:
            self.decide_cancelled = True
            raise
        if "decide" in self.errors:
            raise self.errors["decide"]
        return self.replies[min(idx, len(self.replies) - 1)]

    async def speak(self, text: str) -> bytes:
        self.spoken.append(text)
        if self.delays[2]:
            await asyncio.sleep(self.delays[2])
        if "speak" in self.errors:
            raise self.errors["speak"]
        return self.speak_pcm


    def services(self) -> CallerServices:
        return CallerServices(hear=self.hear, decide=self.decide, speak=self.speak)


async def _run_prepared(
    scenario: Scenario,
    behaviour: MockBehaviour,
    caller: SimulatedCaller,
) -> tuple[TestCall, CallSetup]:
    async with MockTarget(behaviour=behaviour) as mock:
        target, setup, _ = make_setup(ws_base(mock), SetupOpts(greeting_timeout_s=3.0))
        result = await place_call(
            scenario, target, RUN_ID, "clean", None, caller=caller, setup=setup
        )
    return result, setup


async def _run(
    scenario: Scenario,
    behaviour: MockBehaviour,
    fakes: _Fakes,
    *,
    thresholds: Thresholds | None = None,
) -> tuple[TestCall, CallSetup]:
    caller = await SimulatedCaller.prepare(
        scenario,
        thresholds=thresholds or make_thresholds(),
        services=fakes.services(),
    )
    return await _run_prepared(scenario, behaviour, caller)


@pytest.mark.parametrize(
    "fixture", ["scenario_simulated.yaml", "scenario_simulated_bank.yaml"]
)
async def test_conversation_reaches_goal_and_speaks_goodbye(fixture: str) -> None:
    fakes = _Fakes(
        transcripts=("नमस्कार", "फवारणी करा"),
        replies=(
            Reply("कापसावर कीड आहे", end=False, goal_met=False),
            Reply("धन्यवाद", end=True, goal_met=True),
        ),
    )
    beh = MockBehaviour(greeting=voice(0.5), reply=voice(0.5), reply_delays_s=(0.3,), pace=2.0)
    res, setup = await _run(load_sim_scenario(fixture), beh, fakes)
    assert (res.status, res.end_reason) == ("valid", "scenario_end")
    assert_three_files(setup.store, res)
    assert fakes.histories == [
        [Said("agent", "नमस्कार")],
        [Said("agent", "नमस्कार"), Said("caller", "कापसावर कीड आहे"), Said("agent", "फवारणी करा")],
    ]
    assert fakes.spoken == ["कापसावर कीड आहे", "धन्यवाद"]
    assert len(_speech_spans(setup.store.get_file(res.files["frames.jsonl"]))) == 2


async def test_end_without_goal_met_speaks_goodbye_as_farmer_gave_up() -> None:
    fakes = _Fakes(replies=(Reply("ठीक आहे, ठेवतो", end=True, goal_met=False),))
    res, setup = await _run(load_sim_scenario(), MockBehaviour(greeting=voice(0.4), pace=2.0), fakes)
    assert (res.status, res.end_reason) == ("valid", "farmer_gave_up")
    assert fakes.spoken == ["ठीक आहे, ठेवतो"]
    assert len(_speech_spans(setup.store.get_file(res.files["frames.jsonl"]))) == 1


@pytest.mark.parametrize(
    ("last_goal_met", "want_reason"),
    [(False, "farmer_gave_up"), (True, "scenario_end")],
    ids=["gave_up", "goal_met"],
)
async def test_max_turns_stops_speaking_after_limit(
    last_goal_met: bool, want_reason: str
) -> None:
    fakes = _Fakes(
        transcripts=("g", "a1", "a2"),
        replies=(
            Reply("q1", end=False, goal_met=False),
            Reply("q2", end=False, goal_met=False),
            Reply("q3", end=False, goal_met=last_goal_met),
        ),
    )
    beh = MockBehaviour(greeting=voice(0.4), reply=voice(0.4), reply_delays_s=(0.2,), pace=2.0)
    res, setup = await _run(load_sim_scenario(), beh, fakes, thresholds=make_thresholds(max_turns=2))
    assert (res.status, res.end_reason) == ("valid", want_reason)
    assert len(fakes.histories) == 3
    assert fakes.spoken == ["q1", "q2"]
    assert len(_speech_spans(setup.store.get_file(res.files["frames.jsonl"]))) == 2


async def test_no_answer_passes_none_without_calling_hear() -> None:
    fakes = _Fakes(
        replies=(
            Reply("प्रश्न", end=False, goal_met=False),
            Reply("कोणी नाही का, ठेवतो", end=True, goal_met=False),
        ),
    )
    res, setup = await _run(
        load_sim_scenario(),
        MockBehaviour(greeting=voice(0.4), reply=b"", pace=2.0),
        fakes,
        thresholds=make_thresholds(no_answer_s=3.0),
    )
    assert (res.status, res.end_reason) == ("valid", "farmer_gave_up")
    assert len(fakes.heard) == 1
    assert len(fakes.histories) == 2 and fakes.histories[1][-1] == Said("agent", None)
    assert fakes.spoken == ["प्रश्न", "कोणी नाही का, ठेवतो"]
    assert len(_speech_spans(setup.store.get_file(res.files["frames.jsonl"]))) == 2


async def test_empty_transcript_passes_empty_string() -> None:
    fakes = _Fakes(transcripts=("",), replies=(Reply("ऐकू आलं नाही", end=True, goal_met=False),))
    res, _ = await _run(load_sim_scenario(), MockBehaviour(greeting=voice(0.4), pace=2.0), fakes)
    assert (res.status, res.end_reason) == ("valid", "farmer_gave_up")
    assert fakes.histories == [[Said("agent", "")]]


async def test_agent_continues_while_decide_slow_merges_into_one_turn() -> None:
    fakes = _Fakes(
        transcripts=("part1", "part1 part2"),
        replies=(
            Reply("never spoken", end=False, goal_met=False),
            Reply("final reply", end=True, goal_met=True),
        ),
        delays=(0.0, 0.8, 0.0),
    )
    beh = MockBehaviour(greeting=voice(0.4), prompt=voice(0.4), prompt_after_s=0.7, pace=2.0)
    res, _ = await _run(load_sim_scenario(), beh, fakes)
    assert (res.status, res.end_reason) == ("valid", "scenario_end")
    assert fakes.spoken == ["final reply"]
    assert len(fakes.heard) == 2
    assert len(fakes.heard[1]) > len(fakes.heard[0]) + round(0.4 * RATE) * 2
    assert fakes.histories[-1] == [Said("agent", "part1 part2")]


async def test_hear_receives_only_new_agent_audio_on_second_turn() -> None:
    fakes = _Fakes(
        transcripts=("g", "r"),
        replies=(Reply("q", end=False, goal_met=False), Reply("bye", end=True, goal_met=True)),
    )
    beh = MockBehaviour(greeting=voice(1.5), reply=voice(0.6), reply_delays_s=(0.3,), pace=2.0)
    res, _ = await _run(load_sim_scenario(), beh, fakes)
    assert (res.status, res.end_reason) == ("valid", "scenario_end")
    assert len(fakes.heard) == 2
    second = fakes.heard[1]
    assert 0.4 <= len(second) / (2 * RATE) <= 0.6 + 1.5
    assert _is_loud(second)


async def test_silence_keeps_real_time_pace_during_slow_hear_decide_speak() -> None:
    fakes = _Fakes(delays=(1.0, 1.0, 1.0))
    res, setup = await _run(load_sim_scenario(), MockBehaviour(greeting=voice(0.4), pace=2.0), fakes)
    assert (res.status, res.end_reason) == ("valid", "scenario_end")
    frames = setup.store.get_file(res.files["frames.jsonl"])
    _assert_real_time_pace(frames)
    spans = _speech_spans(frames)
    assert len(spans) == 1 and spans[0][0] >= 3.7
    during = [ln for ln in _sent_audio_lines(frames) if 0.9 <= float(ln["t"]) <= 3.7]
    assert len(during) >= 85 and all(not ln.get("speech") for ln in during)


async def test_agent_hangup_cancels_running_decide() -> None:
    fakes = _Fakes(block_decide=True)
    beh = MockBehaviour(greeting=voice(0.4), hang_up_after_s=0.8, pace=2.0)
    res, _ = await _run(load_sim_scenario(), beh, fakes)
    assert (res.status, res.end_reason) == ("valid", "bot_ended")
    assert fakes.decide_cancelled is True


@pytest.mark.parametrize("stage", ["hear", "decide", "speak"])
async def test_service_failed_preserves_error_text(stage: str) -> None:
    msg = "Sarvam speech-to-text failed: HTTP 503"
    fakes = _Fakes(errors={stage: ServiceFailed(msg)})
    res, _ = await _run(load_sim_scenario(), MockBehaviour(greeting=voice(0.4), pace=2.0), fakes)
    assert (res.status, res.end_reason, res.error) == ("invalid", "error", msg)


async def test_unexpected_decide_error_does_not_leak_text() -> None:
    fakes = _Fakes(errors={"decide": RuntimeError("secret-decide-detail")})
    res, _ = await _run(load_sim_scenario(), MockBehaviour(greeting=voice(0.4), pace=2.0), fakes)
    assert (res.status, res.end_reason) == ("invalid", "error")
    assert res.error is not None and "secret-decide-detail" not in res.error


async def test_speak_returning_silence_is_invalid() -> None:
    fakes = _Fakes(speak_pcm=b"\x00" * (RATE * 2))
    res, _ = await _run(load_sim_scenario(), MockBehaviour(greeting=voice(0.4), pace=2.0), fakes)
    assert (res.status, res.end_reason) == ("invalid", "error")


async def test_prepare_rejects_scripted_scenario() -> None:
    fakes = _Fakes()
    with pytest.raises(ValueError):
        await SimulatedCaller.prepare(
            load_scenario(),
            thresholds=make_thresholds(),
            services=fakes.services(),
        )


async def test_max_duration_mid_conversation_ends_as_timeout() -> None:
    fakes = _Fakes(transcripts=("g", "a"), replies=(Reply("अजून सांगा", end=False, goal_met=False),))
    beh = MockBehaviour(greeting=voice(0.4), reply=voice(0.4), reply_delays_s=(0.4,), pace=2.0)
    res, _ = await _run(
        load_sim_scenario(max_duration_s=2.5), beh, fakes, thresholds=make_thresholds(max_turns=10)
    )
    assert (res.status, res.end_reason) == ("valid", "timeout")


async def test_three_lines_do_not_reload_vad_after_prepare(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scenario = load_sim_scenario()
    fakes = _Fakes(
        transcripts=("g", "a1", "a2"),
        replies=(
            Reply("l1", end=False, goal_met=False),
            Reply("l2", end=False, goal_met=False),
            Reply("l3", end=True, goal_met=True),
        ),
    )
    resets = 0
    at_speak: list[int] = []

    async def _speak(text: str) -> bytes:
        at_speak.append(resets)
        return await fakes.speak(text)

    caller = await SimulatedCaller.prepare(
        scenario,
        thresholds=make_thresholds(),
        services=CallerServices(hear=fakes.hear, decide=fakes.decide, speak=_speak),
    )

    def _fail(_rate: int) -> Any:
        raise AssertionError("load_vad called after prepare")

    orig_reset = caller._line_vad._model.reset_states

    def _count_reset(*args: Any, **kwargs: Any) -> Any:
        nonlocal resets
        resets += 1
        return orig_reset(*args, **kwargs)

    monkeypatch.setattr("apps.evals.caller.simulated.load_vad", _fail)
    monkeypatch.setattr(caller._line_vad._model, "reset_states", _count_reset)
    beh = MockBehaviour(greeting=voice(0.4), reply=voice(0.4), reply_delays_s=(0.2,), pace=2.0)
    res, setup = await _run_prepared(scenario, beh, caller)
    assert (res.status, res.end_reason) == ("valid", "scenario_end")
    assert fakes.spoken == ["l1", "l2", "l3"]
    assert len(_speech_spans(setup.store.get_file(res.files["frames.jsonl"]))) == 3
    counts = [*at_speak, resets]
    assert len(counts) == 4 and counts[0] < counts[1] < counts[2] < counts[3]
