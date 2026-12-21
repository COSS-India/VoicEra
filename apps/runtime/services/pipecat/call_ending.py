"""Graceful LLM call ending via Pipecat function calling."""

from __future__ import annotations

from typing import Any

from loguru import logger
from pipecat.adapters.schemas.function_schema import FunctionSchema
from pipecat.adapters.schemas.tools_schema import ToolsSchema
from pipecat.frames.frames import EndWorkerFrame, Frame, FunctionCallResultProperties, LLMContextFrame
from pipecat.processors.aggregators.llm_context import LLMContext, NOT_GIVEN
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.services.llm_service import FunctionCallParams
from pipecat.turns.user_mute.base_user_mute_strategy import BaseUserMuteStrategy


class CallEndingGate(FrameProcessor):
    """Sits just before the model; once the call is ending, no request reaches it.

    Ending is graceful, so the goodbye already queued still plays. But speech
    the caller makes around the goodbye can still be transcribed while the
    call closes, start a new turn and send the model a request: Blue Dots'
    bridge answered one as a fresh session, the reply was spoken, and the
    close never completed (2026-12-07). Only model requests are dropped.
    """

    def __init__(self) -> None:
        super().__init__()
        self._closing = False
        self._reason = ""

    @property
    def closing(self) -> bool:
        return self._closing

    @property
    def reason(self) -> str:
        return self._reason

    def close(self, reason: str = "end_conversation") -> None:
        """Stop model requests; ``reason`` says what is ending the call, for the log."""
        if not self._closing:
            self._reason = reason
        self._closing = True

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if self._closing and direction == FrameDirection.DOWNSTREAM and isinstance(frame, LLMContextFrame):
            logger.info("Call ending ({}): dropped a model request", self._reason)
            return
        await self.push_frame(frame, direction)


class CallEndingUserMuteStrategy(BaseUserMuteStrategy):
    """Mutes the caller once the call is ending (end_conversation or the time limit).

    Caller speech starts a turn, and a turn interrupts the bot, which throws away
    what it was about to say: on 17 Dec a caller said "ok" as the 5-minute limit
    hit and the closing line was dropped, so the call ended with no goodbye.
    Muted, the caller can't cancel the goodbye; the call is ending anyway.
    """

    def __init__(self, gate: CallEndingGate) -> None:
        super().__init__()
        self._gate = gate

    async def process_frame(self, frame: Frame) -> bool:
        await super().process_frame(frame)
        return self._gate.closing


def _make_end_conversation(gate: CallEndingGate | None):
    # The docstring below is the tool description the model sees: keep it as is.
    async def end_conversation(params: FunctionCallParams) -> None:
        """End the conversation and shut down the bot.

        Call this when the user says goodbye or the task is complete.
        """
        if gate is not None:
            gate.close("end_conversation")
        # No model run after this result: the call is ending, and a follow-up
        # request was answered as a fresh turn and spoken before the line
        # closed (Blue Dots bridge, 2026-12-07).
        await params.result_callback(
            {"status": "ended"}, properties=FunctionCallResultProperties(run_llm=False)
        )
        await params.llm.push_frame(EndWorkerFrame(), FrameDirection.DOWNSTREAM)

    return end_conversation


end_conversation = _make_end_conversation(None)


def _call_ending_enabled(behaviour: dict[str, Any]) -> bool:
    ending = behaviour.get("automatic_call_ending") or {}
    return bool(ending.get("enabled") and ending.get("graceful_llm_call_ending"))


def _append_tools(context: LLMContext, tools: list[Any]) -> None:
    existing = context.tools
    if existing is NOT_GIVEN:
        context.set_tools(tools)
        return

    if not isinstance(existing, ToolsSchema):
        context.set_tools(tools)
        return

    names = {tool.name for tool in existing.standard_tools}
    merged = list(existing.standard_tools)
    for tool in tools:
        name = tool.name if isinstance(tool, FunctionSchema) else tool.__name__
        if name in names:
            continue
        merged.append(tool)
        names.add(name)

    context.set_tools(merged)


def configure_call_ending(
    behaviour: dict[str, Any],
    *,
    context: LLMContext,
    agent_id: str | None = None,
) -> CallEndingGate | None:
    """Register end_conversation on the LLM context when call ending is enabled.

    Returns the gate to place just before the model, or None when disabled.
    """
    if not _call_ending_enabled(behaviour):
        return None

    gate = CallEndingGate()
    _append_tools(context, [_make_end_conversation(gate)])
    logger.info("Graceful LLM call ending enabled agent_id={}", agent_id)
    return gate
