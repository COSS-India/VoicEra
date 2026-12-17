"""TurnTrace: what happened on one turn of one call."""

from __future__ import annotations

from typing import Literal

from apps.evals.contracts.common import SCHEMA_VERSION, ConditionTag, ContractModel


class TurnTrace(ContractModel):
    """Everything measured on one turn. Times are seconds from call start."""

    schema_version: str = SCHEMA_VERSION
    call_ref: str
    turn: int
    known_text: str | None
    caller_audio_unclear: bool
    caller_speech_end_t: float | None
    production_asr_text: str | None
    production_asr_source: Literal["frame", "api", "none"]
    bot_text: str | None
    tts_input_text: str | None
    tts_input_source: Literal["frame", "api", "log", "none"]
    reference_uncertain: bool
    roundtrip_text: str | None
    bot_speech_start_t: float | None
    bot_speech_end_t: float | None
    reply_latency_client_s: float | None
    reply_latency_server_s: float | None
    stage_s: dict[str, float] | None
    """Seconds per stage, keys ``asr``, ``llm``, ``tts``."""
    condition: ConditionTag
