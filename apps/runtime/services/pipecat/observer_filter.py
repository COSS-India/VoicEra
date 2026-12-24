"""Keep raw audio frames away from pipeline observers that never read them.

Pipecat's ``WorkerObserver`` hands every frame, at every hop between two
processors, to every observer through that observer's own queue and task. In a
call most of those frames are raw audio (caller audio every 20 ms, bot audio as
it plays), but the observers this runtime attaches only react to events:
speaking started or stopped, connect, start and end, function calls, metrics.
Profiled at 300 calls, queuing and waking observers for those audio frames was
~12% of a runtime process's CPU.

``install()`` makes ``WorkerObserver`` skip audio frames for observers known not
to use them. An observer it does not recognise still gets every frame, and RTVI
gets audio while it is sending audio levels. All metrics stay as they were.
``RUNTIME_OBSERVER_AUDIO_FILTER=0`` turns the filter off.
"""

from __future__ import annotations

import os
from typing import Any

from loguru import logger
from pipecat.frames.frames import AudioRawFrame, InputAudioRawFrame, OutputAudioRawFrame
from pipecat.observers.base_observer import BaseObserver
from pipecat.observers.startup_timing_observer import StartupTimingObserver
from pipecat.observers.turn_tracking_observer import TurnTrackingObserver
from pipecat.observers.user_bot_latency_observer import UserBotLatencyObserver
from pipecat.pipeline import worker_observer
from pipecat.pipeline.worker import IdleFrameObserver
from pipecat.processors.frameworks.rtvi.observer import RTVIObserver

# Observers whose on_push_frame / on_process_frame never look at audio frames
# (checked against Pipecat 1.8.1). TurnTraceObserver is matched by name: its
# module pulls in OpenTelemetry, which is optional.
_AUDIO_BLIND: tuple[type, ...] = (
    TurnTrackingObserver,
    UserBotLatencyObserver,
    StartupTimingObserver,
)
_AUDIO_BLIND_NAMES = frozenset({"TurnTraceObserver"})
_AUDIO_TYPES = (InputAudioRawFrame, OutputAudioRawFrame)

_installed = False


def wants_audio(observer: BaseObserver) -> bool:
    """Whether ``observer`` can do anything with a raw audio frame."""
    if isinstance(observer, RTVIObserver):
        params = getattr(observer, "_params", None)
        if params is None:
            return True
        return bool(params.user_audio_level_enabled or params.bot_audio_level_enabled)
    if isinstance(observer, IdleFrameObserver):
        kinds = getattr(observer, "_idle_timeout_frames", None)
        if kinds is None:
            return True
        return any(
            issubclass(kind, AudioRawFrame) or any(issubclass(a, kind) for a in _AUDIO_TYPES)
            for kind in kinds
        )
    blind = isinstance(observer, _AUDIO_BLIND) or type(observer).__name__ in _AUDIO_BLIND_NAMES
    return not blind  # an observer we do not know keeps every frame


async def _send_to_proxy(self: Any, data: Any) -> None:
    proxies = self._proxies
    if not proxies:
        return
    if isinstance(getattr(data, "frame", None), AudioRawFrame):
        wants = self.__dict__.setdefault("_audio_wanted", {})
        for observer, proxy in proxies.items():
            wanted = wants.get(id(observer))
            if wanted is None:
                wanted = wants[id(observer)] = wants_audio(observer)
            if wanted:
                await proxy.queue.put(data)
        return
    for proxy in proxies.values():
        await proxy.queue.put(data)


def install() -> bool:
    """Patch ``WorkerObserver`` once per process. Returns whether the filter is on."""
    global _installed
    if _installed:
        return True
    if os.getenv("RUNTIME_OBSERVER_AUDIO_FILTER", "1").strip() == "0":
        logger.info("Observer audio filter off (RUNTIME_OBSERVER_AUDIO_FILTER=0)")
        return False
    worker_observer.WorkerObserver._send_to_proxy = _send_to_proxy
    _installed = True
    logger.info("Observer audio filter on: audio frames reach only observers that use them")
    return True
