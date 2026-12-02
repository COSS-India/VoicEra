"""Keypad (DTMF) capability decisions per telephony provider."""

import pytest
from loguru import logger
from pipecat.audio.dtmf.types import KeypadEntry
from pipecat.frames.frames import InputDTMFFrame
from pipecat.serializers.plivo import PlivoFrameSerializer
from pipecat.tests.utils import run_test

from apps.telephony.dtmf_capability import KeypadEvidenceProbe, resolve_keypad_input
from apps.telephony.providers.vi.serializers import ViFrameSerializer
from apps.telephony.providers.vobiz.serializers import VobizFrameSerializer

ON = {"dtmf": {"enabled": True}}


def _plivo() -> PlivoFrameSerializer:
    params = PlivoFrameSerializer.InputParams(auto_hang_up=False)
    return PlivoFrameSerializer("s", "c", params=params)


def _vi() -> ViFrameSerializer:
    return ViFrameSerializer(room_id="r", call_id="c")


def test_off_unless_agent_enables_it():
    d = resolve_keypad_input(_plivo(), {})
    assert (d.keypad_input, d.prompt_mode, d.aggregator_enabled) == ("off", "say_only", False)


def test_documented_provider_is_on():
    d = resolve_keypad_input(_plivo(), ON)
    assert (d.provider, d.keypad_input, d.prompt_mode) == ("plivo", "on", "say_or_type")


@pytest.mark.parametrize(
    "serializer", [_vi(), VobizFrameSerializer(stream_sid="s", call_sid="c")]
)
def test_unverified_provider_is_trial_and_never_type_only(serializer):
    d = resolve_keypad_input(serializer, ON)
    assert d.keypad_input == "on_trial"
    assert d.prompt_mode == "say_or_type"
    assert d.aggregator_enabled


def test_unknown_serializer_is_speech_only():
    d = resolve_keypad_input(object(), ON)
    assert (d.provider_support, d.keypad_input, d.prompt_mode) == ("none", "off", "say_only")
    assert d.as_prompt_variables() == {"keypad_input": "off", "input_mode": "say_only"}


@pytest.mark.asyncio
async def test_probe_logs_first_key_once_and_never_the_digit():
    seen: list[str] = []
    sink = logger.add(lambda m: seen.append(str(m)), level="INFO")
    try:
        probe = KeypadEvidenceProbe(resolve_keypad_input(_vi(), ON), "call-1")
        frames = [InputDTMFFrame(KeypadEntry("7")), InputDTMFFrame(KeypadEntry("9"))]
        down, _ = await run_test(probe, frames_to_send=frames, expected_down_frames=None)
    finally:
        logger.remove(sink)
    hits = [s for s in seen if "keypad_evidence" in s]
    assert len(hits) == 1
    assert "7" not in hits[0] and "9" not in hits[0]
    assert sum(isinstance(f, InputDTMFFrame) for f in down) == 2  # frames pass through
