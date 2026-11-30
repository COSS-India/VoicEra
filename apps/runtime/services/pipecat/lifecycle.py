"""Pipeline run lifecycle and call finalization."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from loguru import logger
from pipecat.pipeline.worker import PipelineWorker
from pipecat.workers.runner import WorkerRunner

from apps.runtime.services.backend import backend_client
from apps.runtime.services.pipecat.metrics.writer import CallMetricsWriter
from apps.runtime.services.storage.recording import CallRecording
from apps.runtime.services.storage.transcript import TranscriptWriter


@dataclass
class SessionContext:
    org_id: str
    call_id: str | None
    session_label: str
    finalize_call: bool
    agent_id: str | None
    sample_rate: int
    transcript_writer: TranscriptWriter | None = None
    metrics_writer: CallMetricsWriter | None = None
    call_recording: CallRecording | None = None


async def finalize_call(org_id: str, call_id: str) -> None:
    try:
        await backend_client.update_call(
            call_id,
            org_id,
            {
                "end_time_utc": datetime.now(timezone.utc).isoformat(),
                "status": "completed",
                "call_response": "answered",
            },
        )
        await backend_client.notify_campaign_call_status(org_id, call_id, "answered")
    except Exception:
        logger.warning(
            "Failed to finalize call call_id={}",
            call_id,
            exc_info=True,
        )


async def _call_end_steps(ctx: SessionContext) -> None:
    """Run every call-end step even if one fails, then raise the first failure.

    Each step is logged when it fails, so a failed transcript upload can never
    silently take the recording (or the call's status) down with it.
    """
    steps: list[tuple[str, Callable[[], Awaitable[None]]]] = []
    if ctx.transcript_writer:
        steps.append(("transcript", ctx.transcript_writer.flush))
    if ctx.metrics_writer:
        steps.append(("metrics", ctx.metrics_writer.flush))
    if ctx.finalize_call and ctx.call_id:
        call_id = ctx.call_id

        async def finalize() -> None:
            await finalize_call(ctx.org_id, call_id)

        steps.append(("finalize_call", finalize))
    # Last, so waiting for the audio never delays the call's status. After the
    # transcript, because muting uses what its redaction found.
    if ctx.call_recording:
        recording, writer = ctx.call_recording, ctx.transcript_writer

        async def flush_recording() -> None:
            await recording.flush(writer.turn_timings if writer else None)

        steps.append(("recording", flush_recording))

    first_error: BaseException | None = None
    for name, step in steps:
        try:
            await step()
        except Exception as exc:  # noqa: BLE001
            logger.exception("Call end step failed step={} call_id={}", name, ctx.call_id)
            first_error = first_error or exc
    if first_error is not None:
        raise first_error


async def run_with_lifecycle(worker: PipelineWorker, ctx: SessionContext) -> None:
    runner = WorkerRunner(handle_sigint=False)
    logger.info(
        "Starting pipeline agent_id={} {} sample_rate={}",
        ctx.agent_id,
        ctx.session_label,
        ctx.sample_rate,
    )
    await runner.add_workers(worker)
    try:
        await runner.run()
    finally:
        await _call_end_steps(ctx)
