"""Pipecat pipeline component construction."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from loguru import logger
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker, ProcessorUnusablePolicy
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.processors.audio.audio_buffer_processor import AudioBufferProcessor
from pipecat.transports.websocket.fastapi import (
    FastAPIWebsocketParams,
    FastAPIWebsocketTransport,
)
from pipecat.turns.user_mute import MuteUntilFirstBotCompleteUserMuteStrategy
from pipecat.turns.user_start import (
    MinWordsUserTurnStartStrategy,
    VADUserTurnStartStrategy,
)
from pipecat.turns.user_turn_strategies import UserTurnStrategies
from starlette.websockets import WebSocket

from apps.runtime.services.knowledge.setup import configure_knowledge_base
from apps.runtime.services.language_switch.pool import configured_languages
from apps.runtime.services.language_switch.tools import configure_language_switching
from apps.runtime.services.lid import (
    HttpLidBackend,
    LidGateProcessor,
    agent_switch_mode,
    apply_agent_lid_overrides,
    load_lid_settings,
    uses_lid_gate,
)
from apps.runtime.services.pipecat.call_ending import configure_call_ending
from apps.runtime.services.pipecat.config import PipelineConfig
from apps.runtime.services.pipecat.metrics.writer import CallMetricsWriter
from apps.runtime.services.pipecat.observer_filter import install as install_observer_filter
from apps.runtime.services.pipecat.reply_language import with_reply_language
from apps.runtime.services.pipecat.smart_turn import default_stop_strategies
from apps.runtime.services.pipecat.vad import (
    VadProfileSwitcher,
    vad_params_from_behaviour,
)
from apps.runtime.services.privacy.audio import recording_enabled
from apps.runtime.services.privacy.redaction import is_enabled as pii_redaction_enabled
from apps.runtime.services.privacy.rtvi import RedactingRTVIProcessor
from apps.runtime.services.storage.recording import CallRecording, TimedAudioBufferProcessor
from apps.runtime.services.storage.transcript import TranscriptWriter


# Once per process: raw audio frames skip observers that never read them.
install_observer_filter()


@dataclass
class PipelineComponents:
    transport: FastAPIWebsocketTransport
    pipeline: Pipeline
    worker: PipelineWorker
    user_aggregator: Any
    assistant_aggregator: Any
    llm: Any
    audiobuffer: AudioBufferProcessor
    context: LLMContext
    transcript_writer: TranscriptWriter | None = None
    metrics_writer: CallMetricsWriter | None = None
    call_recording: CallRecording | None = None


def build_pipeline_components(
    *,
    websocket: WebSocket,
    serializer: Any,
    sample_rate: int,
    stt: Any,
    tts: Any,
    llm: Any,
    system_prompt: str,
    config: PipelineConfig,
    agent: dict[str, Any],
    org_id: str,
    behaviour: dict[str, Any],
) -> PipelineComponents:
    speaking_vad = vad_params_from_behaviour(behaviour, key="vad")
    idle_vad = vad_params_from_behaviour(behaviour, key="vad_idle")
    vad_analyzer = SileroVADAnalyzer(
        sample_rate=sample_rate,
        params=idle_vad,
    )
    vad_switcher = VadProfileSwitcher(
        vad_analyzer,
        speaking=speaking_vad,
        idle=idle_vad,
    )

    # Stock Pipecat 1.8 recording: after transport.output(), at pipeline rate.
    # AudioBufferProcessor resamples inbound frames; WAV uses on_audio_data rate.
    # The timed subclass also notes agent sentence timings, so PII can be
    # muted in the stored recording. CALL_RECORDING_ENABLED=false: no buffering.
    audiobuffer = TimedAudioBufferProcessor(
        num_channels=1,
        enable_turn_audio=False,
        auto_start_recording=recording_enabled(),
        sample_rate=sample_rate,
    )

    transport = FastAPIWebsocketTransport(
        websocket=websocket,
        params=FastAPIWebsocketParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            add_wav_header=False,
            serializer=serializer,
        ),
    )

    messages: list[dict[str, str]] = []
    system_prompt = with_reply_language(system_prompt, agent)
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    context = LLMContext(messages)
    user_params = LLMUserAggregatorParams(
        vad_analyzer=vad_analyzer,
        user_idle_timeout=config.user_idle_timeout,
        user_mute_strategies=(
            [MuteUntilFirstBotCompleteUserMuteStrategy()]
            if config.ignore_user_speech_before_greeting
            else []
        ),
    )
    # interruption_min_words == 0 → Silero VAD only (no transcript/word gate).
    # > 0 → replace default start strategies with MinWords (STT word count).
    # Leaving strategies unset would keep Pipecat's default, which also includes
    # TranscriptionUserTurnStartStrategy — still word/transcript based.
    if config.interruption_min_words > 0:
        user_params.user_turn_strategies = UserTurnStrategies(
            start=[
                MinWordsUserTurnStartStrategy(
                    min_words=config.interruption_min_words
                )
            ],
            stop=default_stop_strategies(),
        )
    else:
        user_params.user_turn_strategies = UserTurnStrategies(
            start=[VADUserTurnStartStrategy()],
            stop=default_stop_strategies(),
        )
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context, user_params=user_params
    )

    kb_context_processor = configure_knowledge_base(
        agent,
        org_id=org_id,
        context=context,
        aggregators=(user_aggregator, assistant_aggregator),
    )
    configure_call_ending(
        behaviour,
        context=context,
        agent_id=agent.get("agent_id"),
    )
    configure_language_switching(
        agent,
        context=context,
        stt_switcher=stt,
        tts_switcher=tts,
        llm_switcher=llm,
        agent_id=agent.get("agent_id"),
    )

    pipeline_processors: list[Any] = [
        transport.input(),
        vad_switcher,
    ]

    # Optional audio LID gate before STT for lid and hybrid agents.
    agent_langs = configured_languages(agent)
    switch_mode = agent_switch_mode(agent)
    if uses_lid_gate(switch_mode) and len(agent_langs) > 1:
        lid_settings = load_lid_settings()
        if lid_settings is None:
            logger.warning(
                "switch_mode={} but no LID slot is deployed on model-server; {}",
                switch_mode,
                "continuing with DLS"
                if switch_mode == "hybrid"
                else "continuing without audio LID",
            )
        else:
            lid_settings = apply_agent_lid_overrides(lid_settings, agent)
            logger.info(
                "LID gate url={}{} min_seconds={} languages={}",
                lid_settings.url,
                lid_settings.path,
                lid_settings.min_seconds,
                agent_langs,
            )
            pipeline_processors.append(
                LidGateProcessor(
                    settings=lid_settings,
                    backend=HttpLidBackend(
                        base_url=lid_settings.url,
                        path=lid_settings.path,
                        timeout_seconds=lid_settings.timeout_seconds,
                    ),
                    configured_languages=agent_langs,
                    stt_switcher=stt,
                    sample_rate=sample_rate,
                    vad_params=speaking_vad,
                )
            )

    pipeline_processors.extend(
        [
            stt,
            user_aggregator,
        ]
    )
    if kb_context_processor is not None:
        pipeline_processors.append(kb_context_processor)
    # Official order: … → tts → transport.output() → audiobuffer → …
    tail: list[Any] = [llm, tts, transport.output(), audiobuffer, assistant_aggregator]
    pipeline_processors.extend(tail)

    pipeline = Pipeline(pipeline_processors)

    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(
            audio_in_sample_rate=sample_rate,
            audio_out_sample_rate=sample_rate,
            enable_metrics=True,
            enable_usage_metrics=False,
            send_initial_empty_metrics=False,
        ),
        idle_timeout_secs=None,
        processor_unusable_policy=ProcessorUnusablePolicy.END,
        # The live transcript the browser test panel shows travels over RTVI.
        # None keeps Pipecat's default processor.
        rtvi_processor=RedactingRTVIProcessor() if pii_redaction_enabled() else None,
    )

    return PipelineComponents(
        transport=transport,
        pipeline=pipeline,
        worker=worker,
        user_aggregator=user_aggregator,
        assistant_aggregator=assistant_aggregator,
        llm=llm,
        audiobuffer=audiobuffer,
        context=context,
    )
