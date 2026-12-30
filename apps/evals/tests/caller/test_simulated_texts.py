"""Tests for simulated caller metadata and simulated_texts recording (S1-R18)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from itertools import pairwise
from typing import Any

import pytest

from apps.evals.calibration.mock_target import MockBehaviour, MockCall, MockTarget
from apps.evals.caller.caller_llm import Reply, Said, load_prompt
from apps.evals.caller.client import FRAME_SAMPLES
from apps.evals.caller.place_call import CallSetup, place_call
from apps.evals.caller.services import ServiceFailed
from apps.evals.caller.simulated import CallerServices, SimulatedCaller
from apps.evals.common.config import Thresholds
from apps.evals.contracts import TestCall
from apps.evals.tests.caller.place_call_helpers import (
    RATE,
    RUN_ID,
    FailingS3,
    SetupOpts,
    SilentCaller,
    load_scenario,
    make_setup,
    ws_base,
)
from apps.evals.tests.caller.test_scripted import _speech_spans
from apps.evals.tests.caller.test_simulated import (
    _Fakes,
    _run,
    load_sim_scenario,
    make_thresholds,
)
from apps.evals.tests.caller.voice import voice

pytestmark = pytest.mark.asyncio
_KEYS = {"who", "text", "start_s", "end_s"}


@pytest.fixture(autouse=True)
def _eval_org(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVAL_ORG_ID", "eval_org")


def _parse_texts(setup: CallSetup, res: TestCall) -> tuple[str, list[dict[str, Any]]]:
    assert "simulated_texts" in res.files
    raw = setup.store.get_file(res.files["simulated_texts"]).decode("utf-8")
    lines = [json.loads(line) for line in raw.splitlines()]
    assert lines
    for ln in lines:
        assert set(ln) == _KEYS and ln["who"] in ("agent", "caller")
    return raw, lines


def _pairs(lines: list[dict[str, Any]]) -> list[tuple[str, str | None]]:
    return [(ln["who"], ln["text"]) for ln in lines]


def _first_recv_t(frames_jsonl: bytes) -> float:
    for raw in frames_jsonl.decode("utf-8").splitlines():
        ln = json.loads(raw)
        if ln.get("dir") == "recv" and ln.get("type") == "audio":
            return float(ln["t"])
    raise AssertionError("no received audio frame in frames.jsonl")


def _decide_on_second(
    second: Callable[[], Awaitable[Reply]],
) -> Callable[[list[Said]], Awaitable[Reply]]:
    calls = 0

    async def _decide(_history: list[Said]) -> Reply:
        nonlocal calls
        calls += 1
        if calls == 1:
            return Reply("प्रश्न", end=False, goal_met=False)
        return await second()

    return _decide


async def _run_with_mock(
    behaviour: MockBehaviour, services: CallerServices,
    *, thresholds: Thresholds | None = None, opts: SetupOpts | None = None,
) -> tuple[TestCall, CallSetup, MockCall]:
    scenario = load_sim_scenario()
    caller = await SimulatedCaller.prepare(
        scenario, thresholds=thresholds or make_thresholds(), services=services
    )
    async with MockTarget(behaviour=behaviour) as mock:
        target, setup, _ = make_setup(ws_base(mock), opts or SetupOpts(greeting_timeout_s=3.0))
        res = await place_call(scenario, target, RUN_ID, "clean", None, caller=caller, setup=setup)
    return res, setup, mock.calls[0]


async def test_simulated_metadata_and_json_round_trip() -> None:
    beh, ver = MockBehaviour(greeting=voice(0.4), pace=2.0), load_prompt().version
    res, _ = await _run(load_sim_scenario(), beh, _Fakes())
    assert res.simulated == {
        "provider": "openai",
        "model": "gpt-6-luna",
        "prompt_version": ver,
        "temperature": 0.7,
        "goal_met": True,
    }
    assert TestCall.model_validate_json(res.model_dump_json()) == res

    base = make_thresholds()
    sim = base.simulated_caller.model_copy(
        update={"llm_provider": "openrouter", "llm_model": "openai/gpt-5", "llm_temperature": 0.2}
    )
    res2, _ = await _run(load_sim_scenario(), beh, _Fakes(), thresholds=base.model_copy(update={"simulated_caller": sim}))
    assert res2.simulated == {
        "provider": "openrouter",
        "model": "openai/gpt-5",
        "prompt_version": ver,
        "temperature": 0.2,
        "goal_met": True,
    }


@pytest.mark.parametrize(
    ("end", "goal", "expected_reason"),
    [
        (True, True, "caller_ended"),
        (True, False, "caller_ended"),
        (False, True, "max_turns"),
        (False, False, "max_turns"),
    ],
)
async def test_goal_met_when_caller_finishes(
    end: bool, goal: bool, expected_reason: str
) -> None:
    replies = (
        (Reply("धन्यवाद", end=True, goal_met=goal),)
        if end
        else (
            Reply("प्रश्न", end=False, goal_met=False),
            Reply("धन्यवाद", end=False, goal_met=goal),
        )
    )
    beh = MockBehaviour(greeting=voice(0.4), reply=voice(0.4), reply_delays_s=(0.2,), pace=2.0)
    thresholds = make_thresholds() if end else make_thresholds(max_turns=1)
    res, _ = await _run(load_sim_scenario(), beh, _Fakes(replies=replies), thresholds=thresholds)
    assert res.simulated is not None
    assert (res.end_reason, res.simulated["goal_met"]) == (expected_reason, goal)
    assert res.simulated["goal_met"] is goal


async def test_texts_format_marathi_goodbye_and_times() -> None:
    fakes = _Fakes(
        transcripts=("नमस्कार", "फवारणी करा"),
        replies=(
            Reply("कापसावर कीड आहे", end=False, goal_met=False),
            Reply("धन्यवाद", end=True, goal_met=True),
        ),
        speak_pcm=b"\x00" * (round(0.5 * RATE) * 2) + voice(0.6),
    )
    beh = MockBehaviour(greeting=voice(0.5), reply=voice(0.5), reply_delays_s=(0.3,), pace=2.0)
    res, setup, mock_call = await _run_with_mock(beh, fakes.services())
    assert (res.status, res.end_reason) == ("valid", "caller_ended")
    raw, lines = _parse_texts(setup, res)
    assert "\\u" not in raw
    assert _pairs(lines) == [
        ("agent", "नमस्कार"),
        ("caller", "कापसावर कीड आहे"),
        ("agent", "फवारणी करा"),
        ("caller", "धन्यवाद"),
    ]
    frames = setup.store.get_file(res.files["frames.jsonl"])
    spans = _speech_spans(frames)
    caller_lines = [ln for ln in lines if ln["who"] == "caller"]
    assert len(caller_lines) == len(spans) == 2
    for ln, (sp_start, sp_end) in zip(caller_lines, spans, strict=True):
        assert abs(ln["start_s"] - sp_start) <= 0.1 and abs(ln["end_s"] - sp_end) <= 0.1

    t0 = mock_call.spoken[0].start - _first_recv_t(frames)
    agent_lines = [ln for ln in lines if ln["who"] == "agent"]
    assert len(agent_lines) == len(mock_call.spoken) == 2
    for ln, sp in zip(agent_lines, mock_call.spoken, strict=True):
        assert abs(ln["start_s"] - (sp.start - t0)) <= 0.3
        assert abs(ln["end_s"] - (sp.end - t0)) <= 0.3

    for prev, cur in pairwise(lines):
        assert prev["start_s"] < prev["end_s"] <= cur["start_s"] < cur["end_s"]


async def test_no_answer_and_unclear_agent_lines() -> None:
    fakes = _Fakes(
        replies=(
            Reply("प्रश्न", end=False, goal_met=False),
            Reply("कोणी नाही का", end=True, goal_met=False),
        ),
    )
    res, setup = await _run(
        load_sim_scenario(),
        MockBehaviour(greeting=voice(0.4), reply=b"", pace=2.0),
        fakes,
        thresholds=make_thresholds(no_answer_s=3.0),
    )
    _, lines = _parse_texts(setup, res)
    assert lines[2] == {"who": "agent", "text": None, "start_s": None, "end_s": None}

    unclear = _Fakes(transcripts=("",), replies=(Reply("ऐकू आलं नाही", end=True, goal_met=False),))
    res2, setup2 = await _run(load_sim_scenario(), MockBehaviour(greeting=voice(0.4), pace=2.0), unclear)
    _, lines2 = _parse_texts(setup2, res2)
    assert lines2[0]["who"] == "agent" and lines2[0]["text"] == ""
    assert isinstance(lines2[0]["start_s"], float) and isinstance(lines2[0]["end_s"], float)
    assert 0.0 <= lines2[0]["start_s"] < lines2[0]["end_s"]


async def test_saved_when_agent_hangs_up_during_decide() -> None:
    fakes = _Fakes(transcripts=("नमस्कार", "उत्तर"))

    async def _block() -> Reply:
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    beh = MockBehaviour(
        greeting=voice(0.4), reply=voice(0.4), reply_delays_s=(0.2,), hang_up_after_s=1.2, pace=2.0
    )
    services = CallerServices(hear=fakes.hear, decide=_decide_on_second(_block), speak=fakes.speak)
    res, setup, _ = await _run_with_mock(
        beh, services, thresholds=make_thresholds(stop_gap_s=0.4)
    )
    assert (res.status, res.end_reason) == ("valid", "bot_ended")
    assert res.simulated is not None and res.simulated["goal_met"] is None
    _, lines = _parse_texts(setup, res)
    assert _pairs(lines) == [("agent", "नमस्कार"), ("caller", "प्रश्न"), ("agent", "उत्तर")]


async def test_saved_on_call_timeout() -> None:
    fakes = _Fakes(
        transcripts=("नमस्कार", "अजून माहिती"),
        replies=(Reply("अजून सांगा", end=False, goal_met=False),),
    )
    beh = MockBehaviour(greeting=voice(0.4), reply=voice(0.4), reply_delays_s=(0.4,), pace=2.0)
    res, setup = await _run(
        load_sim_scenario(max_duration_s=2.5), beh, fakes, thresholds=make_thresholds(max_turns=10)
    )
    assert (res.status, res.end_reason) == ("valid", "timeout")
    assert res.simulated is not None and res.simulated["goal_met"] is None
    _, lines = _parse_texts(setup, res)
    assert len(lines) >= 2 and _pairs(lines[:2]) == [("agent", "नमस्कार"), ("caller", "अजून सांगा")]
    assert [ln["who"] for ln in lines] == ["agent" if i % 2 == 0 else "caller" for i in range(len(lines))]


async def test_saved_when_decide_fails_on_second_turn() -> None:
    fakes = _Fakes(transcripts=("नमस्कार", "फवारणी करा"))

    async def _fail() -> Reply:
        raise ServiceFailed("OpenAI caller LLM failed: HTTP 503")

    beh = MockBehaviour(greeting=voice(0.4), reply=voice(0.4), reply_delays_s=(0.2,), pace=2.0)
    services = CallerServices(hear=fakes.hear, decide=_decide_on_second(_fail), speak=fakes.speak)
    res, setup, _ = await _run_with_mock(beh, services)
    assert (res.status, res.end_reason) == ("invalid", "error")
    assert res.simulated is not None and res.simulated["goal_met"] is None
    _, lines = _parse_texts(setup, res)
    assert _pairs(lines) == [("agent", "नमस्कार"), ("caller", "प्रश्न"), ("agent", "फवारणी करा")]
    assert isinstance(lines[2]["start_s"], float) and isinstance(lines[2]["end_s"], float)


async def test_caller_line_cut_off_by_timeout_has_null_end() -> None:
    fakes = _Fakes(
        transcripts=("नमस्कार",),
        replies=(Reply("लांब प्रश्न", end=False, goal_met=False),),
        speak_pcm=voice(3.0),
    )
    res, setup = await _run(
        load_sim_scenario(max_duration_s=1.6),
        MockBehaviour(greeting=voice(0.4), pace=2.0),
        fakes,
        thresholds=make_thresholds(stop_gap_s=0.3),
    )
    assert (res.status, res.end_reason) == ("valid", "timeout")
    _, lines = _parse_texts(setup, res)
    assert _pairs(lines) == [("agent", "नमस्कार"), ("caller", "लांब प्रश्न")]
    spans = _speech_spans(setup.store.get_file(res.files["frames.jsonl"]))
    assert len(spans) == 1 and isinstance(lines[1]["start_s"], float)
    assert abs(lines[1]["start_s"] - spans[0][0]) <= 0.1 and lines[1]["end_s"] is None


async def test_goal_met_preserved_when_agent_hangs_up_during_goodbye() -> None:
    fakes = _Fakes(
        transcripts=("नमस्कार",),
        replies=(Reply("धन्यवाद", end=True, goal_met=True),),
        speak_pcm=voice(3.0),
    )
    scenario = load_sim_scenario()
    caller = await SimulatedCaller.prepare(
        scenario, thresholds=make_thresholds(stop_gap_s=0.3), services=fakes.services()
    )
    async with MockTarget(
        behaviour=MockBehaviour(greeting=voice(0.4), pace=2.0),
        hang_up_after=round(1.8 * RATE / FRAME_SAMPLES),
    ) as mock:
        target, setup, _ = make_setup(ws_base(mock), SetupOpts(greeting_timeout_s=3.0))
        res = await place_call(scenario, target, RUN_ID, "clean", None, caller=caller, setup=setup)
    assert res.simulated is not None
    assert (res.status, res.end_reason, res.simulated["goal_met"]) == ("valid", "bot_ended", True)
    assert res.simulated["goal_met"] is True
    _, lines = _parse_texts(setup, res)
    assert _pairs(lines) == [("agent", "नमस्कार"), ("caller", "धन्यवाद")]
    assert lines[1]["end_s"] is None


async def test_simulated_texts_upload_failure_marks_call_invalid() -> None:
    beh = MockBehaviour(greeting=voice(0.4), pace=2.0)
    opts = SetupOpts(greeting_timeout_s=3.0, s3=FailingS3(fail_suffix="simulated_texts"))
    res, _, _ = await _run_with_mock(beh, _Fakes().services(), opts=opts)
    assert (res.status, res.error) == ("invalid", "recording not saved: OSError")
    assert "simulated_texts" not in res.files


async def test_non_simulated_caller_has_no_simulated_metadata_or_texts() -> None:
    async with MockTarget(behaviour=MockBehaviour(greeting=voice(0.4), pace=2.0)) as mock:
        target, setup, _ = make_setup(ws_base(mock), SetupOpts(greeting_timeout_s=3.0))
        res = await place_call(
            load_scenario(), target, RUN_ID, "clean", None, caller=SilentCaller(frames=4), setup=setup
        )
    assert res.status == "valid" and res.simulated is None and "simulated_texts" not in res.files


async def test_agent_speaks_on_while_we_think_is_saved_once() -> None:
    fakes = _Fakes(
        transcripts=("part1", "part1 part2"),
        replies=(
            Reply("never spoken", end=False, goal_met=False),
            Reply("final reply", end=True, goal_met=True),
        ),
        delays=(0.0, 0.8, 0.0),
    )
    beh = MockBehaviour(greeting=voice(0.4), prompt=voice(0.4), prompt_after_s=0.7, pace=2.0)
    res, setup, mock_call = await _run_with_mock(beh, fakes.services())
    assert (res.status, res.end_reason) == ("valid", "caller_ended")
    _, lines = _parse_texts(setup, res)
    assert _pairs(lines) == [("agent", "part1 part2"), ("caller", "final reply")]
    frames = setup.store.get_file(res.files["frames.jsonl"])
    t0 = mock_call.spoken[0].start - _first_recv_t(frames)
    assert len(mock_call.spoken) == 2
    assert abs(lines[0]["start_s"] - (mock_call.spoken[0].start - t0)) <= 0.3
    assert abs(lines[0]["end_s"] - (mock_call.spoken[-1].end - t0)) <= 0.3
