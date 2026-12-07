"""Unit tests for graceful LLM call ending."""

from __future__ import annotations

import pytest

from pipecat.processors.aggregators.llm_context import LLMContext, NOT_GIVEN

from apps.runtime.services.pipecat.call_ending import configure_call_ending, end_conversation


async def _kb_tool(params, query: str) -> None:
    """Search attached knowledge-base documents for relevant information.

    Args:
        query: Natural-language search query.
    """
    await params.result_callback({"query": query})


def test_configure_call_ending_disabled() -> None:
    context = LLMContext([])
    configure_call_ending({}, context=context)
    assert context.tools is NOT_GIVEN


def test_configure_call_ending_registers_tool() -> None:
    context = LLMContext([])
    configure_call_ending(
        {
            "automatic_call_ending": {
                "enabled": True,
                "graceful_llm_call_ending": True,
            }
        },
        context=context,
    )

    names = {tool.name for tool in context.tools.standard_tools}
    assert names == {"end_conversation"}


def test_configure_call_ending_appends_to_existing_tools() -> None:
    context = LLMContext([])
    context.set_tools([_kb_tool])
    configure_call_ending(
        {
            "automatic_call_ending": {
                "enabled": True,
                "graceful_llm_call_ending": True,
            }
        },
        context=context,
    )

    names = {tool.name for tool in context.tools.standard_tools}
    assert names == {"_kb_tool", "end_conversation"}


def test_configure_call_ending_skips_duplicate() -> None:
    context = LLMContext([])
    context.set_tools([end_conversation])
    configure_call_ending(
        {
            "automatic_call_ending": {
                "enabled": True,
                "graceful_llm_call_ending": True,
            }
        },
        context=context,
    )

    assert len(context.tools.standard_tools) == 1


@pytest.mark.asyncio
async def test_end_conversation_asks_for_no_further_model_run() -> None:
    """A follow-up model request after hanging up was answered and spoken (2026-12-07)."""
    from unittest.mock import AsyncMock, MagicMock

    from pipecat.frames.frames import EndWorkerFrame
    from pipecat.processors.frame_processor import FrameDirection

    from apps.runtime.services.pipecat.call_ending import end_conversation

    params = MagicMock()
    params.result_callback = AsyncMock()
    params.llm.push_frame = AsyncMock()
    await end_conversation(params)

    result, = params.result_callback.await_args.args
    assert result == {"status": "ended"}
    assert params.result_callback.await_args.kwargs["properties"].run_llm is False
    frame, direction = params.llm.push_frame.await_args.args
    assert isinstance(frame, EndWorkerFrame) and direction == FrameDirection.DOWNSTREAM


_ENABLED = {"automatic_call_ending": {"enabled": True, "graceful_llm_call_ending": True}}


def test_call_ending_gate_only_when_enabled() -> None:
    from apps.runtime.services.pipecat.call_ending import CallEndingGate

    assert configure_call_ending({}, context=LLMContext([])) is None
    assert isinstance(configure_call_ending(_ENABLED, context=LLMContext([])), CallEndingGate)


@pytest.mark.asyncio
async def test_gate_passes_model_requests_until_the_call_ends() -> None:
    from pipecat.frames.frames import LLMContextFrame
    from pipecat.tests.utils import run_test

    from apps.runtime.services.pipecat.call_ending import CallEndingGate

    received, _ = await run_test(
        CallEndingGate(),
        frames_to_send=[LLMContextFrame(context=LLMContext([]))],
        expected_down_frames=[LLMContextFrame],
    )


@pytest.mark.asyncio
async def test_after_end_conversation_a_late_turn_never_reaches_the_model() -> None:
    """Replays 2026-12-07: a word heard around the goodbye became a new turn while
    the call closed; it reached the model, was answered and spoken, and the call
    never ended. After end_conversation the request is dropped; speech still plays."""
    from unittest.mock import AsyncMock, MagicMock

    from pipecat.frames.frames import EndWorkerFrame, LLMContextFrame, TTSSpeakFrame
    from pipecat.tests.utils import run_test

    context = LLMContext([])
    gate = configure_call_ending(_ENABLED, context=context)
    # The function Pipecat registers on the model service for this tool.
    tool = next(w for w in context.tools.direct_functions if w.name == "end_conversation")

    params = MagicMock()
    params.result_callback = AsyncMock()
    seen_closing: list[bool] = []

    async def push_frame(frame, direction):
        if isinstance(frame, EndWorkerFrame):
            seen_closing.append(gate.closing)

    params.llm.push_frame = push_frame
    await tool.function(params)

    assert seen_closing == [True]  # closed before the end of the call starts
    assert params.result_callback.await_args.kwargs["properties"].run_llm is False

    await run_test(
        gate,
        frames_to_send=[LLMContextFrame(context=context), TTSSpeakFrame(text="ಧನ್ಯವಾದ")],
        expected_down_frames=[TTSSpeakFrame],
    )


@pytest.mark.asyncio
async def test_the_blue_dots_model_service_runs_the_gated_end_conversation() -> None:
    """What a real call runs: the handler the model service registers from the advertised tools."""
    from unittest.mock import AsyncMock, MagicMock

    from apps.providers.adapters.bluedots.config import BlueDotsLLMConfig
    from apps.providers.adapters.bluedots.service import create_llm

    context = LLMContext([])
    gate = configure_call_ending(_ENABLED, context=context)
    llm = create_llm(BlueDotsLLMConfig.model_validate(
        {"provider": "bluedots", "model": "agent-core", "base_url": "http://bridge.test/v1", "api_key": "x"}))
    llm._register_advertised_tool_handlers(context.tools)

    handler = llm._functions["end_conversation"].handler
    params = MagicMock()
    params.result_callback = AsyncMock()
    params.llm.push_frame = AsyncMock()
    await handler.invoke({}, params)  # as the model service invokes it
    assert gate.closing
