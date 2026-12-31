"""Stress and awkward-agent tests for ScriptedCaller through real place_call."""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any

import pytest

from apps.evals.calibration.mock_target import MockBehaviour, MockCall, MockTarget
from apps.evals.caller.client import FRAME_SAMPLES
from apps.evals.caller.place_call import place_call
from apps.evals.caller.scripted import ScriptedCaller
from apps.evals.caller.turn_model import TurnModel
from apps.evals.common.config import CallerSettings, load_config
from apps.evals.contracts import Scenario, TestCall
from apps.evals.tests.caller.place_call_helpers import (
    RATE,
    RUN_ID,
    FakeApi,
    SetupOpts,
    assert_three_files,
    make_setup,
    ws_base,
)
from apps.evals.tests.caller.test_scripted import (
    _is_loud,
    _scenario,
    _settings,
    _speech_spans,
    _turn,
    _write_wav,
)
from apps.evals.tests.caller.voice import voice

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _eval_org(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVAL_ORG_ID", "eval_org")


def _sent_audio_lines(frames_jsonl: bytes) -> list[dict[str, Any]]:
    return [
        ln
        for raw in frames_jsonl.decode("utf-8").splitlines()
        if (ln := json.loads(raw)).get("dir") == "sent" and ln.get("type") == "audio"
    ]


def _assert_real_time_pace(frames_jsonl: bytes) -> None:
    sent = _sent_audio_lines(frames_jsonl)
    assert len(sent) > 1
    expected = (len(sent) - 1) * FRAME_SAMPLES / RATE
    assert float(sent[-1]["t"]) - float(sent[0]["t"]) == pytest.approx(
        expected, rel=0.05
    )


def _first_loud_after(mock_call: MockCall, since: float) -> float:
    frame = next(a for a in mock_call.audio if a.t >= since and _is_loud(a.pcm))
    return frame.t


async def _prepare_clips(
    root: Path,
    clips: dict[str, bytes],
    *,
    turns: list[dict[str, Any]] | None = None,
    settings: CallerSettings | None = None,
) -> tuple[Scenario, ScriptedCaller]:
    for name, pcm in clips.items():
        _write_wav(root / name, pcm)
    scenario = _scenario(turns or [_turn(name) for name in clips], max_duration_s=20.0)
    caller = await ScriptedCaller.prepare(
        scenario, audio_root=root, settings=settings or _settings()
    )
    return scenario, caller


async def _run_single(
    scenario: Scenario,
    caller: ScriptedCaller,
    mock: MockTarget,
    *,
    greeting_timeout_s: float = 5.0,
) -> tuple[TestCall, list[tuple[float, float]]]:
    async with mock:
        target, setup, _ = make_setup(
            ws_base(mock), SetupOpts(greeting_timeout_s=greeting_timeout_s)
        )
        result = await place_call(
            scenario, target, RUN_ID, "clean", None, caller=caller, setup=setup
        )
    assert_three_files(setup.store, result)
    spans = _speech_spans(setup.store.get_file(result.files["frames.jsonl"]))
    return result, spans


def _assert_fifty_results(
    results: list[TestCall], store: Any, mock_calls: list[MockCall]
) -> None:
    assert len({r.call_ref for r in results}) == 50
    assert len(store.list_calls(RUN_ID)) == 50
    assert len(mock_calls) == 50
    for res in results:
        assert (res.status, res.end_reason) == ("valid", "scenario_end")
        assert_three_files(store, res)
        frames = store.get_file(res.files["frames.jsonl"])
        assert len(_speech_spans(frames)) == 2
        _assert_real_time_pace(frames)
    for mock_call in mock_calls:
        assert len(mock_call.spoken) >= 2


async def _run_fifty(tmp_path: Path, settings: CallerSettings) -> list[MockCall]:
    _write_wav(tmp_path / "line1.wav", voice(0.6))
    _write_wav(tmp_path / "line2.wav", voice(0.6))
    scenario = _scenario([_turn("line1.wav"), _turn("line2.wav")], max_duration_s=20.0)
    callers = await asyncio.gather(
        *(
            ScriptedCaller.prepare(scenario, audio_root=tmp_path, settings=settings)
            for _ in range(50)
        )
    )
    behaviour = MockBehaviour(
        greeting=voice(1.0), reply=voice(1.5), reply_delays_s=(0.4,), pace=2.0
    )
    opts = SetupOpts(
        api=FakeApi(call_id=None),
        max_calls_per_run=50,
        max_parallel_calls=50,
        greeting_timeout_s=5,
    )
    async with MockTarget(behaviour=behaviour) as mock:
        target, setup, _ = make_setup(ws_base(mock), opts)
        results = await asyncio.gather(
            *(
                place_call(
                    scenario, target, RUN_ID, "clean", 50, caller=caller, setup=setup
                )
                for caller in callers
            )
        )
    _assert_fifty_results(results, setup.store, mock.calls)
    return mock.calls


# The CI runner sends a little late under 50 calls (5.07% seen, limit 5%).
@pytest.mark.skipif(os.environ.get("CI") == "true", reason="needs more CPU than CI has")
async def test_fifty_scripted_calls_keep_real_time(tmp_path: Path) -> None:
    mock_calls = await _run_fifty(tmp_path, _settings())
    for mock_call in mock_calls:
        for spoken in mock_call.spoken[:2]:
            gap = _first_loud_after(mock_call, spoken.end) - spoken.end
            assert gap == pytest.approx(0.8, abs=0.3)


async def test_agent_hangs_up_during_our_line(tmp_path: Path) -> None:
    scenario, caller = await _prepare_clips(tmp_path, {"line1.wav": voice(3.0)})
    # Greeting (0.4 s) + gap (0.8 s) = 1.2 s; 2.5 s falls cleanly inside the 3.0 s line.
    hang_up_after = round(2.5 * RATE / FRAME_SAMPLES)
    mock = MockTarget(
        hang_up_after=hang_up_after,
        behaviour=MockBehaviour(greeting=voice(0.4), pace=2.0),
    )
    result, spans = await _run_single(scenario, caller, mock)
    assert (result.status, result.end_reason) == ("valid", "bot_ended")
    assert len(spans) == 1
    assert spans[0][1] - spans[0][0] < 3.0


async def test_agent_ignores_being_talked_over(tmp_path: Path) -> None:
    turns = [
        _turn(
            "line1.wav",
            start={"during_bot_speech_offset_s": 0.5},
            behaviour="talk_over",
        ),
        _turn("line2.wav"),
    ]
    scenario, caller = await _prepare_clips(
        tmp_path, {"line1.wav": voice(0.6), "line2.wav": voice(0.6)}, turns=turns
    )
    behaviour = MockBehaviour(
        greeting=voice(3.0),
        stop_delay_s=None,
        reply=voice(0.4),
        # Start the reply clearly after the 3.0 s greeting ends.
        reply_delays_s=(3.2,),
        pace=2.0,
    )
    mock = MockTarget(behaviour=behaviour)
    result, spans = await _run_single(scenario, caller, mock)
    assert (result.status, result.end_reason) == ("valid", "scenario_end")
    assert len(spans) == 2
    mock_call = mock.calls[0]
    assert len(mock_call.spoken) >= 2
    assert mock_call.spoken[1].caller_end is not None
    second_start = _first_loud_after(mock_call, mock_call.spoken[1].caller_end)
    assert second_start > mock_call.spoken[0].end


async def test_agent_that_never_answers_ends_as_timeout(tmp_path: Path) -> None:
    scenario, caller = await _prepare_clips(tmp_path, {"line1.wav": voice(0.6)})
    scenario = scenario.model_copy(update={"max_duration_s": 4.0})
    mock = MockTarget(behaviour=MockBehaviour(greeting=voice(0.4), pace=2.0))
    t0 = time.monotonic()
    result, spans = await _run_single(scenario, caller, mock)
    elapsed = time.monotonic() - t0
    assert (result.status, result.end_reason) == ("valid", "timeout")
    assert len(spans) == 1
    assert elapsed == pytest.approx(4.0, abs=0.5)


async def test_pause_inside_an_answer_is_not_interrupted(tmp_path: Path) -> None:
    # A real agent paused 1.2 s inside one answer (2026-12-29).
    settings = load_config().thresholds.caller.model_copy(
        update={"use_turn_model": False}
    )
    scenario, caller = await _prepare_clips(
        tmp_path,
        {"line1.wav": voice(0.6), "line2.wav": voice(0.6)},
        settings=settings,
    )
    pause = b"\x00" * (round(1.2 * RATE) * 2)
    behaviour = MockBehaviour(
        greeting=voice(0.4),
        reply=voice(0.6) + pause + voice(0.6),
        reply_delays_s=(0.4,),
        pace=2.0,
    )
    mock = MockTarget(behaviour=behaviour)
    result, spans = await _run_single(scenario, caller, mock)
    assert (result.status, result.end_reason) == ("valid", "scenario_end")
    assert len(spans) == 2
    mock_call = mock.calls[0]
    assert len(mock_call.spoken) >= 2
    second_start = _first_loud_after(mock_call, mock_call.spoken[1].start)
    assert second_start > mock_call.spoken[1].end


async def test_two_scripts_at_once_do_not_mix(tmp_path: Path) -> None:
    (s_short, c_short), (s_long, c_long) = await asyncio.gather(
        _prepare_clips(tmp_path / "short", {"line.wav": voice(0.6)}),
        _prepare_clips(tmp_path / "long", {"line.wav": voice(1.4)}),
    )
    behaviour = MockBehaviour(
        greeting=voice(0.4), reply=voice(0.4), reply_delays_s=(0.4,), pace=2.0
    )
    opts = SetupOpts(api=FakeApi(call_id=None), greeting_timeout_s=5)
    async with MockTarget(behaviour=behaviour) as mock:
        target, setup, _ = make_setup(ws_base(mock), opts)
        res_short, res_long = await asyncio.gather(
            place_call(
                s_short, target, RUN_ID, "clean", 2, caller=c_short, setup=setup
            ),
            place_call(s_long, target, RUN_ID, "clean", 2, caller=c_long, setup=setup),
        )
    for res, expected_s in ((res_short, 0.6), (res_long, 1.4)):
        assert (res.status, res.end_reason) == ("valid", "scenario_end")
        assert_three_files(setup.store, res)
        spans = _speech_spans(setup.store.get_file(res.files["frames.jsonl"]))
        assert len(spans) == 1
        assert spans[0][1] - spans[0][0] == pytest.approx(expected_s, abs=0.15)


@pytest.mark.parametrize(
    ("follow", "talked_over"),
    [(True, False), (False, True)],
    ids=["follow", "silence-only"],
)
async def test_messages_stop_us_talking_over_a_long_pause(
    tmp_path: Path, follow: bool, talked_over: bool
) -> None:
    # Silence sent inside the reply clip still counts as sound while started is active.
    scenario, caller = await _prepare_clips(
        tmp_path,
        {"line1.wav": voice(0.6), "line2.wav": voice(0.6)},
        settings=_settings(gap=2.0).model_copy(update={"follow_bot_messages": follow}),
    )
    pause = b"\x00" * (round(2.5 * RATE) * 2)
    behaviour = MockBehaviour(
        greeting=voice(0.4),
        reply=voice(0.6) + pause + voice(0.6),
        reply_delays_s=(0.4,),
        pace=2.0,
        messages=("bot-started-speaking", "bot-stopped-speaking"),
    )
    mock = MockTarget(behaviour=behaviour)
    result, spans = await _run_single(scenario, caller, mock)
    assert (result.status, result.end_reason) == ("valid", "scenario_end")
    assert len(spans) == 2
    mock_call = mock.calls[0]
    assert len(mock_call.spoken) >= 2
    reply = mock_call.spoken[1]
    second_start = _first_loud_after(mock_call, reply.start)
    if talked_over:
        assert second_start < reply.end
    else:
        assert reply.end < second_start <= reply.end + 0.6


async def test_quick_turns_see_every_answer(tmp_path: Path) -> None:
    # The greeting and the answer are less than the 3 s wait apart,
    # and must not be joined.
    scenario, caller = await _prepare_clips(
        tmp_path,
        {"line1.wav": voice(0.6), "line2.wav": voice(0.6)},
        settings=_settings(gap=3.0),
    )
    behaviour = MockBehaviour(
        greeting=voice(0.4),
        reply=voice(0.6),
        reply_delays_s=(0.4,),
        pace=2.0,
        messages=("bot-started-speaking", "bot-stopped-speaking"),
    )
    mock = MockTarget(behaviour=behaviour)
    result, spans = await _run_single(scenario, caller, mock)
    assert (result.status, result.end_reason) == ("valid", "scenario_end")
    assert len(spans) == 2
    mock_call = mock.calls[0]
    assert len(mock_call.spoken) == 3
    reply = mock_call.spoken[1]
    second_start = _first_loud_after(mock_call, reply.start)
    assert reply.end < second_start <= reply.end + 0.6


async def test_model_failure_is_our_fault(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def boom(_self: object, _pcm: bytes) -> bool:
        raise RuntimeError("turn model broke")

    monkeypatch.setattr(TurnModel, "finished", boom)
    settings = _settings(gap=3.0).model_copy(update={"use_turn_model": True})
    scenario, caller = await _prepare_clips(
        tmp_path, {"line1.wav": voice(0.6)}, settings=settings
    )
    mock = MockTarget(behaviour=MockBehaviour(greeting=voice(0.4), pace=2.0))
    result, _ = await _run_single(scenario, caller, mock)
    assert (result.status, result.end_reason) == ("invalid", "error")


async def test_model_answer_gives_a_quick_turn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def done(_self: object, _pcm: bytes) -> bool:
        return True

    monkeypatch.setattr(TurnModel, "finished", done)
    settings = _settings(gap=3.0).model_copy(update={"use_turn_model": True})
    scenario, caller = await _prepare_clips(
        tmp_path,
        {"line1.wav": voice(0.6), "line2.wav": voice(0.6)},
        settings=settings,
    )
    behaviour = MockBehaviour(
        greeting=voice(0.4),
        reply=voice(0.6),
        reply_delays_s=(0.4,),
        pace=2.0,
    )
    mock = MockTarget(behaviour=behaviour)
    result, spans = await _run_single(scenario, caller, mock)
    assert (result.status, result.end_reason) == ("valid", "scenario_end")
    assert len(spans) == 2
    mock_call = mock.calls[0]
    assert len(mock_call.spoken) >= 2
    reply = mock_call.spoken[1]
    second_start = _first_loud_after(mock_call, reply.start)
    assert reply.end < second_start <= reply.end + 1.0


# 50 turn models are too much for the CI runner: audio went out 8 to 15% late.
@pytest.mark.skipif(os.environ.get("CI") == "true", reason="needs more CPU than CI has")
async def test_fifty_calls_with_the_turn_model(tmp_path: Path) -> None:
    settings = _settings(gap=1.0).model_copy(update={"use_turn_model": True})
    mock_calls = await _run_fifty(tmp_path, settings)
    for mock_call in mock_calls:
        for spoken in mock_call.spoken[:2]:
            gap = _first_loud_after(mock_call, spoken.end) - spoken.end
            assert 0.2 <= gap <= 1.5
