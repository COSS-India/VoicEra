"""Background campaign tasks for ARQ workers."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any

from app.config import settings
from app.services.campaign import campaign_repository as repo
from app.services.campaign.campaign_call_dispatcher import campaign_call_dispatcher
from app.services.campaign.campaign_event_publisher import get_campaign_event_publisher
from app.services.campaign.errors import (
    ConcurrentSlotAcquisitionError,
    PhoneNumberPoolExhaustedError,
)
from app.services.campaign.obd_submit import (
    refresh_obd_campaign_status as refresh_direct_obd_status,
    submit_obd_campaign as submit_direct_obd_campaign,
)
from app.services.campaign.provider_campaign import is_provider_campaign
from app.services.campaign.source_sync_factory import get_sync_service

logger = logging.getLogger(__name__)

PHONE_POOL_EXHAUSTED_KEY = "phone_number_pool_exhausted_attempts"
MAX_PHONE_POOL_ATTEMPTS = 3


async def sync_campaign_source(ctx: dict[str, Any], campaign_id: str) -> None:
    logger.info("Starting source sync for campaign %s", campaign_id)
    try:
        campaign = repo.get_campaign_by_id(campaign_id)
        if not campaign:
            raise ValueError(f"Campaign {campaign_id} not found")
        if is_provider_campaign(campaign):
            await submit_direct_obd_campaign(campaign_id)
            return
        sync_service = get_sync_service(str(campaign.get("source_type") or "csv"))
        rows_synced = await sync_service.sync_source_data(campaign_id)
        if rows_synced == 0:
            repo.update_campaign(
                campaign_id,
                state="completed",
                completed_at=datetime.now(timezone.utc).isoformat(),
                source_sync_status="completed",
                source_last_synced_at=datetime.now(timezone.utc).isoformat(),
            )
            return
        repo.update_campaign(
            campaign_id,
            state="running",
            source_sync_status="completed",
            source_last_synced_at=datetime.now(timezone.utc).isoformat(),
        )
        publisher = await get_campaign_event_publisher()
        await publisher.publish_sync_completed(
            campaign_id=campaign_id,
            total_rows=rows_synced,
            source_type=str(campaign.get("source_type") or ""),
            source_id=str(campaign.get("source_id") or ""),
        )
    except Exception as exc:
        logger.error("Error syncing campaign %s: %s", campaign_id, exc)
        repo.update_campaign(
            campaign_id,
            state="failed",
            source_sync_status="failed",
            source_sync_error=str(exc),
        )
        repo.append_campaign_log(
            campaign_id,
            level="error",
            event="source_sync_failed",
            message=f"Source sync failed: {exc}",
            details={"error": str(exc)},
        )
        raise


async def submit_obd_campaign(ctx: dict[str, Any], campaign_id: str) -> None:
    logger.info("Starting OBD submit for campaign %s", campaign_id)
    redis = ctx.get("redis")
    lock_key = f"obd-submit-lock:{campaign_id}"
    if redis is not None:
        acquired = await redis.set(
            lock_key, "1", nx=True, ex=settings.CAMPAIGN_SYNC_JOB_TIMEOUT
        )
        if not acquired:
            logger.info("OBD submit already running campaign=%s", campaign_id)
            return
    try:
        await submit_direct_obd_campaign(campaign_id)
    except Exception as exc:
        logger.error("OBD submit failed campaign=%s: %s", campaign_id, exc)
        campaign = repo.get_campaign_by_id(campaign_id) or {}
        if campaign.get("state") not in ("failed", "paused", "completed"):
            repo.update_campaign(
                campaign_id,
                state="failed",
                source_sync_status="failed",
                source_sync_error=str(exc),
            )
        raise
    finally:
        if redis is not None:
            await redis.delete(lock_key)


async def refresh_obd_campaign_status(ctx: dict[str, Any], campaign_id: str) -> None:
    await refresh_direct_obd_status(campaign_id)


async def process_campaign_batch(
    ctx: dict[str, Any], campaign_id: str, batch_size: int | None = None
) -> None:
    size = batch_size or settings.CAMPAIGN_BATCH_SIZE
    logger.info("Processing batch campaign=%s size=%s", campaign_id, size)
    failed_count = 0
    try:
        processed_count = await campaign_call_dispatcher.process_batch(
            campaign_id, batch_size=size
        )
        if processed_count > 0:
            repo.reset_campaign_metadata_counter(
                campaign_id, key=PHONE_POOL_EXHAUSTED_KEY
            )
        publisher = await get_campaign_event_publisher()
        await publisher.publish_batch_completed(
            campaign_id=campaign_id,
            processed_count=processed_count,
            failed_count=failed_count,
            batch_size=size,
        )
    except asyncio.CancelledError:
        campaign = repo.get_campaign_by_id(campaign_id) or {}
        metadata = dict(campaign.get("orchestrator_metadata") or {})
        ingest_status = str(metadata.get("bulk_ingest_status") or "")
        logger.warning(
            "Batch cancelled campaign=%s ingest_status=%s",
            campaign_id,
            ingest_status or "none",
        )
        if ingest_status not in {"in_progress", "uncertain"}:
            if ingest_status == "completed":
                recovered = repo.mark_processing_runs_processed(
                    campaign_id,
                    processed_at=datetime.now(timezone.utc).isoformat(),
                )
                if recovered:
                    processed = int(campaign.get("processed_rows") or 0) + recovered
                    repo.update_campaign(campaign_id, processed_rows=processed)
            else:
                repo.requeue_processing_runs_without_call(campaign_id)
        publisher = await get_campaign_event_publisher()
        await publisher.publish_batch_completed(
            campaign_id=campaign_id,
            processed_count=0,
            failed_count=failed_count,
            batch_size=size,
        )
        raise
    except ConcurrentSlotAcquisitionError as exc:
        # Every line is busy with calls longer than the wait. The undialled rows are
        # back in the queue; carry on with the next batch, as lines will free up.
        logger.info("All lines busy campaign=%s, continuing: %s", campaign_id, exc)
        publisher = await get_campaign_event_publisher()
        await publisher.publish_batch_completed(
            campaign_id=campaign_id,
            processed_count=0,
            failed_count=0,
            batch_size=size,
        )
    except PhoneNumberPoolExhaustedError as exc:
        attempt = repo.increment_campaign_metadata_counter(
            campaign_id, key=PHONE_POOL_EXHAUSTED_KEY
        )
        publisher = await get_campaign_event_publisher()
        if attempt < MAX_PHONE_POOL_ATTEMPTS:
            await publisher.publish_batch_completed(
                campaign_id=campaign_id,
                processed_count=0,
                failed_count=0,
                batch_size=size,
            )
            return
        await publisher.publish_batch_failed(
            campaign_id=campaign_id,
            error=str(exc),
            processed_count=0,
        )
        repo.update_campaign(campaign_id, state="failed")
        raise
    except Exception as exc:
        logger.error("Batch failed campaign=%s: %s", campaign_id, exc)
        publisher = await get_campaign_event_publisher()
        await publisher.publish_batch_failed(
            campaign_id=campaign_id,
            error=str(exc),
            processed_count=0,
        )
        repo.update_campaign(campaign_id, state="failed")
        raise
