"""Maximum call length: end the call at the agent's ``behaviour.call_timeout_seconds``.

The clock starts when the pipeline starts (for phone calls, when the media
stream opens, so ringing doesn't count). At the limit no further model reply
is started, the closing line is said (when the agent has one), and the call
ends gracefully. If it hasn't ended a little later, it is cancelled outright.
Null or 0 = no limit.
"""

from __future__ import annotations

import asyncio
from typing import Any

from loguru import logger
from pipecat.frames.frames import CancelFrame, EndFrame, TTSSpeakFrame

# After the graceful end starts, how long before the call is cut outright. A
# graceful end first finishes the reply already being spoken, then says the
# closing line: on 21 Dec that took 35 s (a job list started 1 s before the
# limit). So this only catches a call stuck while ending.
FORCE_AFTER_SECONDS = 60.0


def call_time_limit(behaviour: dict[str, Any] | None) -> float | None:
    raw = (behaviour or {}).get("call_timeout_seconds")
    if isinstance(raw, bool):
        return None
    try:
        seconds = float(raw)
    except (TypeError, ValueError):
        return None
    return seconds if seconds > 0 else None


async def end_call_after(
    worker: Any,
    seconds: float,
    *,
    closing_message: str = "",
    gate: Any | None = None,
    pipeline: Any | None = None,
    label: str = "session",
    force_after: float | None = None,
) -> None:
    """Sleep ``seconds``, then end the call. Cancel this task when the call ends first."""
    await asyncio.sleep(seconds)
    logger.info("Call reached its {:.0f}s limit; ending {}", seconds, label)
    if gate is not None:
        gate.close("call time limit")
    frames: list[Any] = [TTSSpeakFrame(closing_message)] if closing_message else []
    await worker.queue_frames([*frames, EndFrame()])
    if force_after is None:
        force_after = FORCE_AFTER_SECONDS
    await asyncio.sleep(force_after)
    if not worker.has_finished():
        logger.warning("Call didn't end {:.0f}s after its limit; cancelling {}", force_after, label)
        # worker.cancel() alone does nothing here: in pipecat 1.8.1 it queues the
        # CancelFrame behind the EndFrame the worker is still waiting on (21 Dec:
        # logged "cancelling", ended 15 s later on its own). Push it into the
        # pipeline directly, as pipecat does for interruptions; reaching the end
        # of the pipeline it releases that wait.
        if pipeline is not None:
            await pipeline.queue_frame(CancelFrame(reason="call time limit"))
        await worker.cancel(reason="call time limit")
