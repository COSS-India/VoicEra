"""Silence prompts and the silence hang-up (campaign 1, 2026-12-02: silent lines stayed open for minutes)."""

from __future__ import annotations

import pytest
from pipecat.frames.frames import EndWorkerFrame, TTSSpeakFrame

from apps.runtime.services.pipecat.config import pipeline_config_from_behaviour
from apps.runtime.services.pipecat.idle import UserOnlineDetectionHandler


class _Aggregator:
    def __init__(self) -> None:
        self.events: list[str] = []

    async def push_frame(self, frame, direction=None) -> None:
        if isinstance(frame, TTSSpeakFrame):
            self.events.append(f"say:{frame.text}")
        elif isinstance(frame, EndWorkerFrame):
            self.events.append("end")


def _handler(behaviour: dict) -> tuple[UserOnlineDetectionHandler, float]:
    config = pipeline_config_from_behaviour(behaviour)
    handler = UserOnlineDetectionHandler(
        max_repeats=config.online_detection_repeats,
        idle_message=config.online_detection_message,
        closing_message=config.online_detection_closing_message,
        prompt_after_seconds=config.online_detection_seconds,
        hangup_seconds=config.user_silence_hangup_seconds,
        interval_seconds=config.user_idle_timeout,
    )
    return handler, config.user_idle_timeout


def _behaviour(prompt: float, hangup: float, repeats: int = 1) -> dict:
    return {
        "user_online_detection_enabled": True,
        "user_online_detection_seconds": prompt,
        "user_online_detection_repeats": repeats,
        "user_online_detection_message": "still there?",
        "user_online_detection_closing_message": "bye",
        "user_silence_hangup_seconds": hangup,
    }


async def _silence(handler: UserOnlineDetectionHandler, ticks: int) -> list[str]:
    agg = _Aggregator()
    for _ in range(ticks):
        if "end" in agg.events:
            break
        await handler.handle_idle(agg)
    return agg.events


@pytest.mark.asyncio
async def test_campaign_1_settings_now_hang_up_at_30_s():
    """Prompt at 90 s and hang-up at 30 s: the hang-up used to be ignored."""
    handler, tick = _handler(_behaviour(prompt=90, hangup=30))
    assert tick == 30
    assert await _silence(handler, 5) == ["say:bye", "end"]  # at 30 s, before the prompt is due


@pytest.mark.asyncio
async def test_current_settings_prompt_at_10_s_and_end_at_20_s():
    handler, tick = _handler(_behaviour(prompt=10, hangup=30))
    assert tick == 10
    assert await _silence(handler, 5) == ["say:still there?", "say:bye", "end"]


@pytest.mark.asyncio
async def test_hang_up_wins_over_remaining_prompts():
    handler, _ = _handler(_behaviour(prompt=10, hangup=30, repeats=5))
    assert await _silence(handler, 10) == ["say:still there?", "say:still there?", "say:bye", "end"]


@pytest.mark.asyncio
async def test_without_a_hang_up_prompts_then_ends_as_before():
    handler, tick = _handler(_behaviour(prompt=10, hangup=0, repeats=2))
    assert tick == 10
    assert await _silence(handler, 10) == ["say:still there?", "say:still there?", "say:bye", "end"]


@pytest.mark.asyncio
async def test_speech_restarts_the_count():
    handler, _ = _handler(_behaviour(prompt=10, hangup=30, repeats=5))
    assert await _silence(handler, 2) == ["say:still there?", "say:still there?"]
    handler.reset()  # the caller spoke
    assert await _silence(handler, 2) == ["say:still there?", "say:still there?"]


def test_idle_timeout_without_prompts_is_the_hang_up():
    config = pipeline_config_from_behaviour({"user_silence_hangup_seconds": 30})
    assert config.user_idle_timeout == 30
