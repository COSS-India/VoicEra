"""Maximum call length (behaviour.call_timeout_seconds)."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from pipecat.frames.frames import CancelFrame, EndFrame, Frame, LLMContextFrame, TTSSpeakFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

from apps.runtime.services.pipecat import duration
from apps.runtime.services.pipecat.call_ending import CallEndingGate
from apps.runtime.services.pipecat.duration import call_time_limit, end_call_after
from apps.runtime.services.pipecat.lifecycle import SessionContext, run_with_lifecycle


@pytest.mark.parametrize(
    "behaviour, expected",
    [
        ({"call_timeout_seconds": 300}, 300.0),
        ({"call_timeout_seconds": "240"}, 240.0),
        ({"call_timeout_seconds": 0}, None),
        ({"call_timeout_seconds": None}, None),
        ({"call_timeout_seconds": -5}, None),
        ({"call_timeout_seconds": "abc"}, None),
        ({"call_timeout_seconds": True}, None),
        ({}, None),
        (None, None),
    ],
)
def test_call_time_limit(behaviour, expected) -> None:
    assert call_time_limit(behaviour) == expected


class Recorder(FrameProcessor):
    def __init__(self) -> None:
        super().__init__()
        self.seen: list[Frame] = []

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        self.seen.append(frame)
        await self.push_frame(frame, direction)


def _worker(*processors: FrameProcessor) -> PipelineWorker:
    return PipelineWorker(Pipeline(list(processors)), idle_timeout_secs=None)


def _ctx(**kwargs) -> SessionContext:
    return SessionContext(
        org_id="org", call_id=None, session_label="test", finalize_call=False,
        agent_id="a", sample_rate=8000, **kwargs,
    )


@pytest.mark.asyncio
async def test_call_ends_at_the_limit_after_the_closing_line() -> None:
    gate, recorder = CallEndingGate(), Recorder()
    worker = _worker(gate, recorder)
    ctx = _ctx(max_call_seconds=0.3, closing_message="ಧನ್ಯವಾದಗಳು", call_ending_gate=gate)

    await asyncio.wait_for(run_with_lifecycle(worker, ctx), timeout=5)

    assert worker.has_finished()
    assert gate.closing
    assert gate.reason == "call time limit"
    kinds = [type(f) for f in recorder.seen if isinstance(f, (TTSSpeakFrame, EndFrame))]
    assert kinds == [TTSSpeakFrame, EndFrame]
    assert [f.text for f in recorder.seen if isinstance(f, TTSSpeakFrame)] == ["ಧನ್ಯವಾದಗಳು"]


@pytest.mark.asyncio
async def test_no_model_request_after_the_limit() -> None:
    gate, recorder = CallEndingGate(), Recorder()
    worker = _worker(gate, recorder)
    ctx = _ctx(max_call_seconds=0.2, closing_message="bye", call_ending_gate=gate)

    async def late_turn() -> None:
        await asyncio.sleep(0.21)  # a caller turn landing just after the limit
        await worker.queue_frame(LLMContextFrame(context=LLMContext()))

    await asyncio.wait_for(asyncio.gather(run_with_lifecycle(worker, ctx), late_turn()), timeout=5)

    assert not [f for f in recorder.seen if isinstance(f, LLMContextFrame)]


@pytest.mark.asyncio
async def test_no_closing_line_when_the_agent_has_none() -> None:
    recorder = Recorder()
    worker = _worker(recorder)

    await asyncio.wait_for(run_with_lifecycle(worker, _ctx(max_call_seconds=0.2)), timeout=5)

    assert worker.has_finished()
    assert not [f for f in recorder.seen if isinstance(f, TTSSpeakFrame)]


@pytest.mark.asyncio
async def test_a_call_that_ends_first_is_left_alone() -> None:
    recorder = Recorder()
    worker = _worker(recorder)
    ctx = _ctx(max_call_seconds=2, closing_message="bye")

    async def hang_up() -> None:
        await asyncio.sleep(0.1)
        await worker.queue_frame(EndFrame())

    loop = asyncio.get_running_loop()
    started = loop.time()
    await asyncio.wait_for(asyncio.gather(run_with_lifecycle(worker, ctx), hang_up()), timeout=5)
    assert loop.time() - started < 1.5
    await asyncio.sleep(2.1)  # past the limit: the cancelled guard says nothing
    assert not [f for f in recorder.seen if isinstance(f, TTSSpeakFrame)]


@pytest.mark.asyncio
async def test_no_limit_means_no_guard(monkeypatch) -> None:
    called = MagicMock()
    monkeypatch.setattr("apps.runtime.services.pipecat.lifecycle.end_call_after", called)
    worker = _worker(Recorder())

    async def hang_up() -> None:
        await asyncio.sleep(0.1)
        await worker.queue_frame(EndFrame())

    await asyncio.wait_for(asyncio.gather(run_with_lifecycle(worker, _ctx()), hang_up()), timeout=5)
    called.assert_not_called()


@pytest.mark.asyncio
async def test_cancelled_if_it_does_not_end_after_the_limit() -> None:
    worker = MagicMock()
    worker.queue_frames = AsyncMock()
    worker.cancel = AsyncMock()
    worker.has_finished = MagicMock(return_value=False)

    pipeline = MagicMock()
    pipeline.queue_frame = AsyncMock()

    await end_call_after(worker, 0.01, closing_message="bye", pipeline=pipeline, force_after=0.01)

    worker.cancel.assert_awaited_once()
    (frame,), _ = pipeline.queue_frame.await_args
    assert isinstance(frame, CancelFrame)  # straight into the pipeline, not behind the EndFrame


@pytest.mark.asyncio
async def test_not_cancelled_once_it_has_ended() -> None:
    worker = MagicMock()
    worker.queue_frames = AsyncMock()
    worker.cancel = AsyncMock()
    worker.has_finished = MagicMock(return_value=True)

    await end_call_after(worker, 0.01, force_after=0.01)

    worker.cancel.assert_not_awaited()
    assert duration.FORCE_AFTER_SECONDS == 60.0


class HoldsTheEnd(FrameProcessor):
    """Holds the EndFrame, as an output still playing (or stuck) does."""

    def __init__(self, hold: float) -> None:
        super().__init__()
        self._hold = hold

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, EndFrame):
            await asyncio.sleep(self._hold)
        await self.push_frame(frame, direction)


async def _stuck_call_seconds(monkeypatch, *, with_pipeline: bool) -> float:
    monkeypatch.setattr(duration, "FORCE_AFTER_SECONDS", 0.2)
    pipeline = Pipeline([Recorder(), HoldsTheEnd(hold=3.0)])
    worker = PipelineWorker(pipeline, idle_timeout_secs=None)
    ctx = _ctx(max_call_seconds=0.1, pipeline=pipeline if with_pipeline else None)
    loop = asyncio.get_running_loop()
    started = loop.time()
    await asyncio.wait_for(run_with_lifecycle(worker, ctx), timeout=10)
    return loop.time() - started


@pytest.mark.asyncio
async def test_a_call_stuck_while_ending_is_cut(monkeypatch) -> None:
    # limit 0.1 s + cut 0.2 s, though the end is held for 3 s
    assert await _stuck_call_seconds(monkeypatch, with_pipeline=True) < 1.5


@pytest.mark.asyncio
async def test_without_the_direct_cancel_the_cut_waits_for_the_end(monkeypatch) -> None:
    """What 21 Dec showed: worker.cancel() alone only lands once the end is through."""
    assert await _stuck_call_seconds(monkeypatch, with_pipeline=False) >= 3.0
