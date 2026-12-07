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
