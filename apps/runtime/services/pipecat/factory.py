"""Pipecat pipeline component construction."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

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
from apps.runtime.services.pipecat.call_ending import CallEndingUserMuteStrategy, configure_call_ending
from apps.runtime.services.language_switch.tools import configure_language_switching
from apps.runtime.services.pipecat.config import PipelineConfig
from apps.runtime.services.pipecat.metrics.writer import CallMetricsWriter
from apps.runtime.services.pipecat.observer_filter import install as install_observer_filter
from apps.runtime.services.pipecat.smart_turn import (
    SharedSmartTurnAnalyzerV3,
    default_stop_strategies,
)
from apps.runtime.services.pipecat.turns import FinalizedTranscriptUserTurnStopStrategy
from apps.runtime.services.pipecat.vad import vad_params_from_behaviour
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
    call_ending_gate: Any | None = None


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
    recording_sample_rate: int | None = None,
) -> PipelineComponents:
    rec_rate = recording_sample_rate or sample_rate
    capture_tts_before_transport = rec_rate != sample_rate

    vad_analyzer = SileroVADAnalyzer(
        sample_rate=sample_rate,
        params=vad_params_from_behaviour(behaviour),
    )

    audiobuffer = AudioBufferProcessor(
        num_channels=1,
        enable_turn_audio=False,
        auto_start_recording=True,
        sample_rate=rec_rate,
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
    # MinWords starts the turn on a transcript after VAD stop, so the stop
    # strategy must release on a finalized transcript (see turns.py).
    if config.interruption_min_words > 0:
        user_params.user_turn_strategies = UserTurnStrategies(
            start=[
                MinWordsUserTurnStartStrategy(
                    min_words=config.interruption_min_words
                )
            ],
            stop=[
                FinalizedTranscriptUserTurnStopStrategy(
                    turn_analyzer=SharedSmartTurnAnalyzerV3()
                )
            ],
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
    call_ending_gate = configure_call_ending(
        behaviour,
        context=context,
        agent_id=agent.get("agent_id"),
    )
    if call_ending_gate is not None:
        # The aggregator reads this same list, so the rule applies from the start.
        user_params.user_mute_strategies.append(CallEndingUserMuteStrategy(call_ending_gate))
    configure_language_switching(
        agent,
        context=context,
        stt_switcher=stt,
        tts_switcher=tts,
        llm_switcher=llm,
        agent_id=agent.get("agent_id"),
    )

    pipeline_processors = [
        transport.input(),
        stt,
        user_aggregator,
    ]
    if kb_context_processor is not None:
        pipeline_processors.append(kb_context_processor)
    # The gate goes just before the model: once the call is ending, no request reaches it.
    tail: list[Any] = ([call_ending_gate] if call_ending_gate is not None else []) + [llm, tts]
    if capture_tts_before_transport:
        # Record at TTS native rate before transport resamples for the wire.
        tail.extend([audiobuffer, transport.output()])
    else:
        tail.extend([transport.output(), audiobuffer])
    tail.append(assistant_aggregator)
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
        call_ending_gate=call_ending_gate,
    )
