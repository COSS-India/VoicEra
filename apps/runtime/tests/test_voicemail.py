"""An outbound call that voicemail picks up ends before the agent replies (VE-292)."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from pipecat.frames.frames import (
    LLMContextFrame,
    TranscriptionFrame,
    UserStartedSpeakingFrame,
    UserStoppedSpeakingFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.processors.frame_processor import FrameProcessor
from pipecat.turns.user_turn_strategies import ExternalUserTurnStrategies

from apps.runtime.services.pipecat import lifecycle, pipeline
from apps.runtime.services.pipecat.lifecycle import SessionContext, run_with_lifecycle
from apps.runtime.services.pipecat.voicemail import is_voicemail_greeting, register_voicemail_handler

QA_GREETING = (
    "your call has been forwarded to voicemail the person you re trying to reach is not available "
    "at the tone please record your message"
)


@pytest.mark.parametrize(
    "text",
    [
        QA_GREETING,
        "when you have finished recording you may hang up",
        "Please leave a message after the beep.",
        "The person you are calling is not available. Please leave a message.",
        "you have been forwarded to an automated voice messaging system",
        "Forwarded to voice-mail",
        "The mailbox is full",
        "कृपया बीप के बाद अपना संदेश छोड़ें",
        "बीप की आवाज़ के बाद संदेश छोड़ें",
        "You have reached the voicemail of Ravi, leave a message",
        # An English greeting as recognised on a Hindi agent's call.
        "योर कॉल हैज़ बीन फॉरवर्डेड टू वॉइसमेल एट द टोन प्लीज़ रिकॉर्ड योर मैसेज",
        "ದಯವಿಟ್ಟು ಬೀಪ್ ನಂತರ ಸಂದೇಶ ಬಿಡಿ",
        "దయచేసి బీప్ తర్వాత సందేశం ఇవ్వండి",
        "டோன் ஒலித்த பிறகு செய்தி விடுங்கள்",
    ],
)
def test_recorded_greetings_are_voicemail(text: str) -> None:
    assert is_voicemail_greeting(text)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Hello?",
        "I got your voicemail yesterday",
        "He is not available, can I leave a message for him?",
        "my mailbox is full of these letters",
        "My voicemail is full, tell me now",
        "He is out, please leave your message with me",
        "मेरे पास स्टोन क्रशर है",  # contains the letters of "tone"
        "আমার বিপদ হয়েছে",  # "trouble", starts like "beep"
        "हाँ बोलिए",
    ],
)
def test_people_are_not_voicemail(text: str) -> None:
    assert not is_voicemail_greeting(text)


class _Agent(FrameProcessor):
    """Stands in for the LLM: replies a moment after it is asked to."""

    def __init__(self) -> None:
        super().__init__()
        self.replies = 0

    async def process_frame(self, frame: Any, direction: Any) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMContextFrame):
            await asyncio.sleep(0.2)
            self.replies += 1
        await self.push_frame(frame, direction)


async def _call(
    monkeypatch: pytest.MonkeyPatch, *turns: str, update_call: AsyncMock | None = None
) -> tuple[_Agent, list[dict[str, Any]]]:
    """Run a call in which the callee says ``turns``; the agent and the call log updates."""
    # The pipeline loads NLTK data in the background, downloading it if missing.
    monkeypatch.setattr("pipecat.utils.string._sent_tokenizer", lambda: str.splitlines)
    update_call = update_call or AsyncMock()
    monkeypatch.setattr(lifecycle.backend_client, "update_call", update_call)
    monkeypatch.setattr(lifecycle.backend_client, "notify_campaign_call_status", AsyncMock())
    user, _ = LLMContextAggregatorPair(
        LLMContext(), user_params=LLMUserAggregatorParams(user_turn_strategies=ExternalUserTurnStrategies())
    )
    agent = _Agent()
    worker = PipelineWorker(Pipeline([user, agent]), idle_timeout_secs=None)
    ctx = SessionContext(
        org_id="o", call_id="c", session_label="s", finalize_call=True, agent_id="a", sample_rate=8000
    )
    register_voicemail_handler(user, worker, ctx)

    async def speak() -> None:
        for text in turns:
            await worker.queue_frames(
                [
                    UserStartedSpeakingFrame(),
                    TranscriptionFrame(text, "user", "2026-12-29T05:43:18+00:00"),
                    UserStoppedSpeakingFrame(),
                ]
            )
            await asyncio.sleep(0.8)
        await worker.stop_when_done()

    speaking = asyncio.create_task(speak())
    await asyncio.wait_for(run_with_lifecycle(worker, ctx), timeout=20)
    speaking.cancel()
    return agent, [call.args[2] for call in update_call.await_args_list]


@pytest.mark.asyncio
async def test_the_agent_never_replies_to_voicemail(monkeypatch: pytest.MonkeyPatch) -> None:
    agent, updates = await _call(monkeypatch, QA_GREETING, "when you have finished recording you may hang up")
    assert agent.replies == 0
    # Saved at once, then again with the end of the call.
    assert updates[0] == {"call_response": "voicemail"}
    assert (updates[-1]["status"], updates[-1]["call_response"]) == ("completed", "voicemail")


@pytest.mark.asyncio
async def test_voicemail_is_hung_up_on_even_if_saving_it_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    agent, updates = await _call(
        monkeypatch, QA_GREETING, update_call=AsyncMock(side_effect=[RuntimeError("api down"), None])
    )
    assert agent.replies == 0 and updates[-1]["call_response"] == "voicemail"


@pytest.mark.asyncio
async def test_a_slow_save_gives_the_agent_no_time_to_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    async def slow(*_: Any) -> None:
        await asyncio.sleep(1)

    agent, updates = await _call(monkeypatch, QA_GREETING, update_call=AsyncMock(side_effect=slow))
    assert agent.replies == 0 and updates[-1]["call_response"] == "voicemail"


@pytest.mark.asyncio
async def test_a_greeting_split_by_a_pause_is_voicemail(monkeypatch: pytest.MonkeyPatch) -> None:
    _, updates = await _call(monkeypatch, "your call has been forwarded", "to voicemail the person is not available")
    assert updates[-1]["call_response"] == "voicemail"


@pytest.mark.asyncio
async def test_a_person_is_answered_as_before(monkeypatch: pytest.MonkeyPatch) -> None:
    # Voicemail wording late in a conversation is a person talking.
    agent, updates = await _call(monkeypatch, "Hello?", "Yes", "Go on", "I hung up after the beep")
    assert agent.replies == 4 and [u["call_response"] for u in updates] == ["answered"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("call_type", "checked"), [("outbound", True), ("inbound", False), ("web", False)])
async def test_only_outbound_calls_are_checked(monkeypatch: pytest.MonkeyPatch, call_type: str, checked: bool) -> None:
    register = MagicMock()
    monkeypatch.setattr(pipeline, "register_voicemail_handler", register)
    for name in ("build_pipeline_components", "register_all_handlers", "register_call_metrics", "CallMetricsWriter"):
        monkeypatch.setattr(pipeline, name, MagicMock())
    monkeypatch.setattr(pipeline, "run_with_lifecycle", AsyncMock())
    await pipeline.run_pipeline(
        MagicMock(), org_id="o", agent={"config": {}}, serializer=MagicMock(), sample_rate=8000, call_id="c",
        call_log={"call_id": "c", "call_type": call_type}, stt=MagicMock(), tts=MagicMock(), llm=MagicMock(),
    )
    assert register.called is checked
