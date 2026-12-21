"""Still-there prompts and the closing line (idle.py)."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from pipecat.frames.frames import EndWorkerFrame, TTSSpeakFrame

from apps.runtime.services.pipecat.idle import UserOnlineDetectionHandler


def _spoken(aggregator: AsyncMock) -> list[str]:
    return [c.args[0].text for c in aggregator.push_frame.await_args_list if isinstance(c.args[0], TTSSpeakFrame)]


@pytest.mark.asyncio
async def test_prompts_then_closes_in_the_language_the_agent_speaks_now() -> None:
    language = {"code": "kn"}
    handler = UserOnlineDetectionHandler(
        max_repeats=1,
        idle_message="Are you still there?",
        closing_message="Goodbye.",
        by_language={"kn": {"user_online_detection_message": "ಇದ್ದೀರಾ?", "user_online_detection_closing_message": "ನಮಸ್ಕಾರ."}},
        active_language=lambda: language["code"],
    )
    aggregator = AsyncMock()

    await handler.handle_idle(aggregator)
    await handler.handle_idle(aggregator)
    assert _spoken(aggregator) == ["ಇದ್ದೀರಾ?", "ನಮಸ್ಕಾರ."]
    assert isinstance(aggregator.push_frame.await_args_list[-1].args[0], EndWorkerFrame)

    language["code"] = "en"  # no lines of its own: the default ones
    handler.reset()
    aggregator = AsyncMock()
    await handler.handle_idle(aggregator)
    await handler.handle_idle(aggregator)
    assert _spoken(aggregator) == ["Are you still there?", "Goodbye."]
