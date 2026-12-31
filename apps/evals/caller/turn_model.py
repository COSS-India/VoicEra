"""Turn-taking model wrapper for judging whether agent speech has ended."""

from __future__ import annotations

from pipecat.audio.turn.base_turn_analyzer import EndOfTurnState
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3


class TurnModel:
    """The model VoicEra uses to decide that a caller has finished.

    Trained on people, it often mistakes an agent's pause for the end.
    """

    def __init__(self, rate: int) -> None:
        """Create a turn model for audio at ``rate`` Hz."""
        self._analyzer = LocalSmartTurnAnalyzerV3(sample_rate=rate)
        self._analyzer.set_sample_rate(rate)

    async def finished(self, pcm: bytes) -> bool:
        """Return whether the speech in ``pcm`` appears finished."""
        # Clear first: an unfinished verdict keeps the old audio.
        # The model runs on the analyzer's own thread.
        self._analyzer.clear()
        self._analyzer.append_audio(pcm, True)
        state, _ = await self._analyzer.analyze_end_of_turn()
        return state == EndOfTurnState.COMPLETE

    async def close(self) -> None:
        """Release any resources held by the turn model."""
        await self._analyzer.cleanup()
