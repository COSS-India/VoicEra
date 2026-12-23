"""Pipecat pipeline component construction."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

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

from apps.runtime.services.demo.tools import configure_demo_tools
from apps.runtime.services.knowledge.setup import configure_knowledge_base
from apps.runtime.services.pipecat.call_ending import configure_call_ending
from apps.runtime.services.language_switch.tools import configure_language_switching
from apps.runtime.services.pipecat.config import PipelineConfig
from apps.runtime.services.pipecat.metrics.writer import CallMetricsWriter
from apps.runtime.services.pipecat.observer_filter import install as install_observer_filter
from apps.runtime.services.pipecat.turn_taking import turn_stop_strategies
from apps.runtime.services.pipecat.speech_text import SpeechTextFilter
from apps.runtime.services.language_switch.pool import configured_languages
from apps.runtime.services.pipecat.noise_guard import (
    NoiseGuardedSileroVADAnalyzer,
    TranscriptActivityTap,
    noise_guard_from_behaviour,
)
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
    extra_tools: list[Any] | None = None,
    aggregator_hooks: Callable[[LLMContextAggregatorPair], None] | None = None,
    call_id: str | None = None,
) -> PipelineComponents:
    speaking_vad = vad_params_from_behaviour(behaviour, key="vad")
    idle_vad = vad_params_from_behaviour(behaviour, key="vad_idle")
    # Silero, plus a guard that ends a turn stuck "speaking" on background
    # noise (see noise_guard.py).
    noise_guard = noise_guard_from_behaviour(behaviour)
    vad_analyzer = NoiseGuardedSileroVADAnalyzer(
        guard=noise_guard,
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
    # When the caller has finished: Smart Turn for languages it knows, a short
    # timer for the rest (see turn_taking.py).
    stop = turn_stop_strategies(configured_languages(agent), behaviour)
    if config.interruption_min_words > 0:
        user_params.user_turn_strategies = UserTurnStrategies(
            start=[
                MinWordsUserTurnStartStrategy(
                    min_words=config.interruption_min_words
                )
            ],
            stop=stop,
        )
    else:
        user_params.user_turn_strategies = UserTurnStrategies(
            start=[VADUserTurnStartStrategy()],
            stop=stop,
        )
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context, user_params=user_params
    )
    if aggregator_hooks is not None:
        # Generic extension point for a caller that needs to observe turns
        # beyond what this shared pipeline builder does itself — e.g. Copilot
        # voice sessions registering on_user_turn_stopped/on_assistant_turn_stopped
        # to persist transcript turns. factory.py stays agnostic about why.
        aggregator_hooks((user_aggregator, assistant_aggregator))

    kb_context_processor = configure_knowledge_base(
        agent,
        org_id=org_id,
        context=context,
        aggregators=(user_aggregator, assistant_aggregator),
    )
    if extra_tools:
        # Only used by callers with no knowledge-base tool of their own (e.g.
        # Copilot voice sessions, which always have knowledge_base.enabled
        # False) — configure_knowledge_base's own tool-mode path is the only
        # other caller of context.set_tools, so there's no clobbering risk.
        context.set_tools(list(extra_tools))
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
    # Agents built by the no-login demo builder: its six flow and knowledge tools.
    configure_demo_tools(agent, context=context, org_id=org_id, call_id=call_id)

    pipeline_processors = [
        transport.input(),
        vad_switcher,
        stt,
        TranscriptActivityTap(noise_guard),
        user_aggregator,
    ]
    if kb_context_processor is not None:
        pipeline_processors.append(kb_context_processor)
    # Official order: … → tts → transport.output() → audiobuffer → …
    # SpeechTextFilter keeps stage directions and markdown out of the voice.
    tail: list[Any] = [llm, SpeechTextFilter(), tts, transport.output(), audiobuffer, assistant_aggregator]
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
