"""Core Pipecat pipeline orchestration."""

from __future__ import annotations

from typing import Any

from starlette.websockets import WebSocket

from apps.runtime.constants import sandbox_closing_message, sandbox_closing_warning_seconds
from apps.runtime.services.ai_service_factory import build_ai_services
from apps.runtime.services.pipecat.audio import prompts
from apps.runtime.services.pipecat.voice_rule import with_voice_rule
from apps.runtime.services.pipecat.config import pipeline_config_from_behaviour
from apps.runtime.services.pipecat.duration import call_time_limit
from apps.runtime.services.pipecat.events import register_all_handlers
from apps.runtime.services.pipecat.factory import build_pipeline_components
from apps.runtime.services.pipecat.hold import hold_from_behaviour
from apps.runtime.services.pipecat.idle import UserOnlineDetectionHandler
from apps.runtime.services.pipecat.lifecycle import SessionContext, run_with_lifecycle
from apps.runtime.services.pipecat.call_context import (
    participant_phone_from_call_log,
    resolve_call_log,
    wire_llm_call_session,
)
from apps.runtime.services.pipecat.metrics import CallMetricsWriter, register_call_metrics
from apps.runtime.services.pipecat.voicemail import register_voicemail_handler


async def run_pipeline(
    websocket: WebSocket,
    *,
    org_id: str,
    agent: dict[str, Any],
    serializer: Any,
    sample_rate: int,
    call_id: str | None = None,
    custom_variables: dict[str, Any] | None = None,
    session_label: str = "session",
    finalize_call: bool = False,
    call_log: dict[str, Any] | None = None,
    stt: Any | None = None,
    tts: Any | None = None,
    llm: Any | None = None,
    extra_tools: list[Any] | None = None,
    aggregator_hooks: Any = None,
    platform_call: bool = False,
) -> None:
    """Shared Pipecat pipeline for telephony and browser WebSocket agents.

    ``platform_call``: a sandbox call on the shared number, which gets a
    closing line shortly before its time limit.
    """
    if stt is None or tts is None or llm is None:
        stt, tts, llm = await build_ai_services(agent)
    session_call_log = await resolve_call_log(org_id, call_id, call_log)
    participant_phone = participant_phone_from_call_log(session_call_log)
    system_prompt, greeting = prompts(agent, custom_variables=custom_variables)
    system_prompt = with_voice_rule(system_prompt, agent)
    wire_llm_call_session(
        llm,
        call_id=call_id,
        participant_phone=participant_phone,
        spoken_greeting=greeting,
    )
    behaviour = (agent.get("config") or {}).get("behaviour") or {}
    config = pipeline_config_from_behaviour(behaviour)
    hold_handler = hold_from_behaviour(behaviour, tts)

    idle_handler: UserOnlineDetectionHandler | None = None
    if config.online_detection_enabled:
        idle_handler = UserOnlineDetectionHandler(
            max_repeats=config.online_detection_repeats,
            idle_message=config.online_detection_message,
            closing_message=config.online_detection_closing_message,
            by_language=behaviour.get("messages_by_language") or {},
            active_language=lambda: getattr(tts, "active_language", None),
        )

    components = build_pipeline_components(
        websocket=websocket,
        serializer=serializer,
        sample_rate=sample_rate,
        stt=stt,
        tts=tts,
        llm=llm,
        system_prompt=system_prompt,
        config=config,
        agent=agent,
        org_id=org_id,
        behaviour=behaviour,
        extra_tools=extra_tools,
        aggregator_hooks=aggregator_hooks,
        call_id=call_id,
    )

    if call_id:
        metrics_writer = CallMetricsWriter(
            org_id=org_id,
            call_id=call_id,
            session_label=session_label,
            processor_stages={
                **{member.name: "stt" for member in stt.services},
                **{member.name: "tts" for member in tts.services},
                **{member.name: "llm" for member in llm.services},
            },
        )
        register_call_metrics(components.worker, metrics_writer)
        components.metrics_writer = metrics_writer

    register_all_handlers(
        components,
        config=config,
        greeting=greeting,
        session_label=session_label,
        hold_handler=hold_handler,
        idle_handler=idle_handler,
        org_id=org_id,
        call_id=call_id,
        agent=agent,
    )

    ctx = SessionContext(
        org_id=org_id,
        call_id=call_id,
        session_label=session_label,
        finalize_call=finalize_call,
        agent_id=agent.get("agent_id"),
        sample_rate=sample_rate,
        transcript_writer=components.transcript_writer,
        metrics_writer=components.metrics_writer,
        max_call_seconds=call_time_limit(behaviour),
        closing_warning_seconds=sandbox_closing_warning_seconds() if platform_call else None,
        closing_message=sandbox_closing_message() if platform_call else None,
        call_recording=components.call_recording,
    )
    if (session_call_log or {}).get("call_type") == "outbound":
        register_voicemail_handler(components.user_aggregator, components.worker, ctx)
    await run_with_lifecycle(components.worker, ctx)
