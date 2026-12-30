"""xlogix pipeline sample rate: 16 kHz PCM on the wire and in the pipeline."""

from __future__ import annotations

from typing import Any

from apps.telephony.pipeline_rate_helpers import pipeline_sample_rate
from apps.telephony.rates import PipelineRates
from apps.telephony.registry import register_pipeline_rates

WIRE_SAMPLE_RATE = 16000


@register_pipeline_rates("xlogix")
def resolve_xlogix_pipeline_rates(tts: Any) -> PipelineRates:
    return PipelineRates(
        wire_rate=WIRE_SAMPLE_RATE,
        pipeline_rate=pipeline_sample_rate(tts, WIRE_SAMPLE_RATE),
    )
