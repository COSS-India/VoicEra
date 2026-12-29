"""Raw audio frames reach only the observers that use them; everything else is unchanged."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    InputAudioRawFrame,
    TTSAudioRawFrame,
    UserStartedSpeakingFrame,
)
from pipecat.observers.base_observer import BaseObserver, FramePushed
from pipecat.observers.startup_timing_observer import StartupTimingObserver
from pipecat.observers.turn_tracking_observer import TurnTrackingObserver
from pipecat.observers.user_bot_latency_observer import UserBotLatencyObserver
from pipecat.pipeline.worker import IdleFrameObserver
from pipecat.pipeline.worker_observer import WorkerObserver
from pipecat.processors.frame_processor import FrameDirection
from pipecat.processors.frameworks.rtvi.observer import RTVIObserver, RTVIObserverParams

from apps.runtime.services.pipecat import observer_filter


class _Unknown(BaseObserver):
    """An observer the filter has never heard of."""


def _pushed(frame) -> FramePushed:
    return FramePushed(
        source=None, destination=None, frame=frame, direction=FrameDirection.DOWNSTREAM, timestamp=0
    )


def _worker(observers) -> tuple[WorkerObserver, dict]:
    worker = WorkerObserver.__new__(WorkerObserver)
    queues = {o: asyncio.Queue() for o in observers}
    worker._proxies = {o: SimpleNamespace(queue=q) for o, q in queues.items()}
    return worker, queues


@pytest.fixture(autouse=True)
def _filter_on():
    assert observer_filter.install()


def test_metrics_observers_do_not_want_audio():
    for observer in (TurnTrackingObserver(), UserBotLatencyObserver(), StartupTimingObserver()):
        assert observer_filter.wants_audio(observer) is False


def test_rtvi_wants_audio_only_for_audio_levels():
    rtvi = RTVIObserver.__new__(RTVIObserver)
    rtvi._params = RTVIObserverParams()
    assert observer_filter.wants_audio(rtvi) is False
    rtvi._params = RTVIObserverParams(user_audio_level_enabled=True)
    assert observer_filter.wants_audio(rtvi) is True


def test_idle_observer_follows_its_frame_types():
    speaking = IdleFrameObserver(
        idle_event=asyncio.Event(),
        idle_timeout_frames=(BotStartedSpeakingFrame, UserStartedSpeakingFrame),
    )
    audio = IdleFrameObserver(idle_event=asyncio.Event(), idle_timeout_frames=(InputAudioRawFrame,))
    assert observer_filter.wants_audio(speaking) is False
    assert observer_filter.wants_audio(audio) is True


def test_unknown_observers_keep_every_frame():
    assert observer_filter.wants_audio(_Unknown()) is True


def test_audio_skips_blind_observers_and_events_reach_all():
    async def run():
        turns, unknown = TurnTrackingObserver(), _Unknown()
        worker, queues = _worker([turns, unknown])
        caller = InputAudioRawFrame(audio=b"\0\0" * 320, sample_rate=16000, num_channels=1)
        bot = TTSAudioRawFrame(audio=b"\0\0" * 480, sample_rate=24000, num_channels=1)
        await worker._send_to_proxy(_pushed(caller))
        await worker._send_to_proxy(_pushed(bot))
        await worker._send_to_proxy(_pushed(BotStartedSpeakingFrame()))
        assert queues[turns].qsize() == 1  # only the event
        assert queues[unknown].qsize() == 3  # everything

    asyncio.run(run())
