"""Pipeline run lifecycle and call finalization."""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from loguru import logger
from pipecat.pipeline.worker import PipelineWorker
from pipecat.workers.runner import WorkerRunner

from apps.runtime.services.backend import backend_client
from apps.runtime.services.pipecat.duration import end_call_after
from apps.runtime.services.pipecat.metrics.writer import CallMetricsWriter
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
    # End the call after this many seconds (behaviour.call_timeout_seconds); None = no limit.
    max_call_seconds: float | None = None
    # Said before the call ends at the limit (the agent's closing line).
    closing_message: str = ""
    # The call-ending gate, closed at the limit so no new model reply starts.
    call_ending_gate: Any | None = None
    # The worker's pipeline, for cutting a call stuck while ending.
    pipeline: Any | None = None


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


async def run_with_lifecycle(worker: PipelineWorker, ctx: SessionContext) -> None:
    runner = WorkerRunner(handle_sigint=False)
    logger.info(
        "Starting pipeline agent_id={} {} sample_rate={}",
        ctx.agent_id,
        ctx.session_label,
        ctx.sample_rate,
    )
    await runner.add_workers(worker)
    guard = (
        asyncio.create_task(
            end_call_after(
                worker,
                ctx.max_call_seconds,
                closing_message=ctx.closing_message,
                gate=ctx.call_ending_gate,
                pipeline=ctx.pipeline,
                label=ctx.session_label,
            )
        )
        if ctx.max_call_seconds
        else None
    )
    try:
        await runner.run()
    finally:
        if guard is not None:
            guard.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await guard
        if ctx.transcript_writer:
            await ctx.transcript_writer.flush()
        if ctx.metrics_writer:
            await ctx.metrics_writer.flush()
        if ctx.finalize_call and ctx.call_id:
            await finalize_call(ctx.org_id, ctx.call_id)
