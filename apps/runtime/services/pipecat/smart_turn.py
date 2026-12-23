"""Pipecat's default end-of-turn model, loaded once per process instead of per call.

Without a ``stop`` strategy, Pipecat builds ``LocalSmartTurnAnalyzerV3()`` for
every call, and each one loads the Smart Turn ONNX model into a new
InferenceSession: CPU at call setup and a copy of the model in memory per call.
The session holds no per-call state (the audio buffer and timers live on the
analyzer), and ONNX Runtime allows concurrent ``run`` calls on one session, so
each call gets its own analyzer around one shared session. Turn detection is
otherwise exactly Pipecat's default.
"""

from __future__ import annotations

from typing import Any

from pipecat.audio.turn.smart_turn.base_smart_turn import BaseSmartTurn
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
from pipecat.turns.user_stop import TurnAnalyzerUserTurnStopStrategy


class SharedSmartTurnAnalyzerV3(LocalSmartTurnAnalyzerV3):
    """``LocalSmartTurnAnalyzerV3`` whose ONNX session is shared by every instance."""

    _shared: LocalSmartTurnAnalyzerV3 | None = None

    def __init__(self, **kwargs: Any) -> None:
        cls = type(self)
        if cls._shared is None:
            super().__init__(**kwargs)  # loads the model
            cls._shared = self
            return
        BaseSmartTurn.__init__(self, **kwargs)  # per-call state only
        self._log_data = cls._shared._log_data
        self._session = cls._shared._session


def default_stop_strategies() -> list[TurnAnalyzerUserTurnStopStrategy]:
    """Pipecat's default user-turn stop strategy, with the shared model."""
    return [TurnAnalyzerUserTurnStopStrategy(turn_analyzer=SharedSmartTurnAnalyzerV3())]
