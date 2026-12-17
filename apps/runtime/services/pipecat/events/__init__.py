"""Pipeline event handler registration."""

from __future__ import annotations

from typing import TYPE_CHECKING

from apps.runtime.services.demo.tools import (
    keeps_no_recordings,
    keeps_phone_transcript,
    register_preview_phone_transcript,
)
from apps.runtime.services.pipecat.config import PipelineConfig
from apps.runtime.services.pipecat.events.logging import register_turn_logging_handlers
from apps.runtime.services.pipecat.events.recording import register_recording_handlers
from apps.runtime.services.pipecat.events.transport import register_transport_handlers
from apps.runtime.services.pipecat.hold import HoldMessageHandler, register_hold_handlers
from apps.runtime.services.pipecat.idle import (
    UserOnlineDetectionHandler,
    register_idle_handlers,
)
from apps.runtime.services.storage.transcript import register_transcript_file_logging

if TYPE_CHECKING:
    from apps.runtime.services.pipecat.factory import PipelineComponents


def register_all_handlers(
    components: PipelineComponents,
    *,
    config: PipelineConfig,
    greeting: str,
    session_label: str,
    hold_handler: HoldMessageHandler | None,
    idle_handler: UserOnlineDetectionHandler | None,
    org_id: str,
    call_id: str | None,
    agent: dict | None = None,
) -> None:
    # No-login demo calls keep no audio and no transcript file. A preview PHONE
    # call reports its turns to the API (kept masked on its call log) so the
    # builder can show them; browser preview calls keep nothing.
    store = not keeps_no_recordings(agent)
    if call_id and store:
        components.transcript_writer = register_transcript_file_logging(
            components.user_aggregator,
            components.assistant_aggregator,
            org_id=org_id,
            call_id=call_id,
        )
    elif call_id and keeps_phone_transcript(agent):
        register_preview_phone_transcript(
            components.user_aggregator,
            components.assistant_aggregator,
            agent=agent or {},
            org_id=org_id,
            call_id=call_id,
        )
    register_idle_handlers(
        components.user_aggregator,
        online_detection_enabled=config.online_detection_enabled,
        idle_handler=idle_handler,
        closing_message=config.online_detection_closing_message,
    )
    register_hold_handlers(
        components.user_aggregator,
        components.llm,
        hold_handler,
        idle_handler=idle_handler,
    )
    register_turn_logging_handlers(
        components.user_aggregator,
        components.assistant_aggregator,
        session_label=session_label,
    )
    if store:
        components.call_recording = register_recording_handlers(
            components.audiobuffer,
            org_id=org_id,
            call_id=call_id,
        )
    llm_config = ((agent or {}).get("config") or {}).get("models") or {}
    llm_config = llm_config.get("llm_config")
    llm_config = llm_config if isinstance(llm_config, dict) else {}
    agrillm_advisory = (
        llm_config.get("provider") == "agrillm"
        and bool(llm_config.get("send_greeting_to_llm"))
    )
    register_transport_handlers(
        components.transport,
        components.worker,
        session_label=session_label,
        greeting=greeting,
        hold_handler=hold_handler,
        record_greeting_in_llm_context=agrillm_advisory,
    )
