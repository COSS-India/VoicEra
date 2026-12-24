"""Campaign jobs that submit contacts and refresh provider-side progress."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any

from app.services.agent_telephony_service import AgentTelephonyError, load_telephony_client
from app.services.campaign import campaign_repository as repo
from app.services.campaign.provider_campaign import hooks_for, uses_direct_submit
from app.services.campaign.sources.csv import CSVSyncService

logger = logging.getLogger(__name__)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


async def _update(campaign_id: str, **fields: Any) -> None:
    await asyncio.to_thread(repo.update_campaign, campaign_id, **fields)


async def _load(campaign_id: str) -> dict[str, Any] | None:
    return await asyncio.to_thread(repo.get_campaign_by_id, campaign_id)


def _require_hooks(campaign: dict[str, Any]) -> Any:
    hooks = hooks_for(campaign)
    if hooks is None:
        raise ValueError("This campaign provider does not support direct submit")
    return hooks


async def load_obd_numbers(campaign: dict[str, Any]) -> list[str]:
    """Redial children use queued runs; original campaigns read the CSV."""
    campaign_id = str(campaign["campaign_id"])
    hooks = hooks_for(campaign)
    metadata = dict(campaign.get("orchestrator_metadata") or {})
    if metadata.get("parent_campaign_id"):
        phones = await asyncio.to_thread(repo.list_queued_phone_numbers, campaign_id)
        normalize = getattr(hooks, "as_campaign_phone", None)
        if callable(normalize):
            return [normalize(phone) for phone in phones if phone]
        return [phone for phone in phones if phone]

    file_key = str(campaign.get("source_id") or "")
    csv_data = await CSVSyncService()._fetch_csv_data(file_key)
    if not csv_data or len(csv_data) < 2:
        return []
    headers = CSVSyncService.normalize_headers(csv_data[0])
    phones: list[str] = []
    for row in csv_data[1:]:
        context = CSVSyncService.build_context_variables(headers, row)
        phone = str(context.get("phone_number") or "").strip()
        if phone:
            phones.append(phone)
    return phones


def _from_number(campaign: dict[str, Any], client: Any) -> str | None:
    stored = str(campaign.get("from_number") or "").strip()
    if stored:
        return stored
    fallback = getattr(client, "default_from_number", None)
    if callable(fallback):
        dni = fallback()
        if dni:
            return str(dni)
    return None


async def _fail_submit(campaign_id: str, message: str) -> None:
    await _update(
        campaign_id,
        state="failed",
        source_sync_status="failed",
        source_sync_error=message,
    )
    await asyncio.to_thread(
        repo.append_campaign_log,
        campaign_id,
        level="error",
        event="obd_submit_failed",
        message=f"Provider submit failed: {message}",
        details={"error": message},
    )


async def submit_obd_campaign(campaign_id: str) -> None:
    """Ingest campaign numbers to the same provider campaign in packets."""
    campaign = await _load(campaign_id)
    if not campaign:
        raise ValueError(f"Campaign {campaign_id} not found")
    state = str(campaign.get("state") or "")
    if state not in ("syncing", "running"):
        logger.info("Skip OBD submit campaign=%s state=%s", campaign_id, state)
        return

    hooks = _require_hooks(campaign)
    metadata = hooks.metadata(campaign)
    metadata["bulk_submit_mode"] = hooks.SUBMIT_MODE
    ingest_status = str(metadata.get("bulk_ingest_status") or "")
    if ingest_status == "completed":
        return
    if ingest_status == "uncertain":
        logger.error(
            "OBD ingest for %s is uncertain; not retrying automatically",
            campaign_id,
        )
        return

    numbers = await load_obd_numbers(campaign)
    if not numbers:
        now = _now_iso()
        await _update(
            campaign_id,
            state="completed",
            total_rows=0,
            source_sync_status="completed",
            source_last_synced_at=now,
            completed_at=now,
        )
        return

    sent = int(metadata.get("ingest_sent_count") or 0)
    if sent < 0 or sent > len(numbers):
        sent = 0
    provider = str(campaign.get("telephony_provider") or "").strip().lower()

    await _update(
        campaign_id,
        total_rows=len(numbers),
        processed_rows=sent,
        source_sync_status="in_progress",
        orchestrator_metadata=metadata,
        last_activity_at=_now_iso(),
    )

    try:
        client = load_telephony_client(str(campaign["org_id"]), provider)
    except AgentTelephonyError as exc:
        await _fail_submit(campaign_id, str(exc))
        raise

    from_number = _from_number(campaign, client)
    if not from_number:
        message = "No caller number is available for this campaign"
        await _fail_submit(campaign_id, message)
        raise ValueError(message)

    handles = metadata.get("bulk_provider_handles")
    if not isinstance(handles, dict):
        handles = {}

    while sent < len(numbers):
        current = await _load(campaign_id) or {}
        state = str(current.get("state") or "")
        if state == "paused":
            metadata = hooks.metadata(current)
            metadata["bulk_ingest_status"] = "paused"
            await _update(
                campaign_id,
                orchestrator_metadata=metadata,
                last_activity_at=_now_iso(),
            )
            return
        if state not in ("syncing", "running"):
            return

        chunk = hooks.next_packet(numbers, sent)
        metadata = hooks.metadata(current)
        metadata["bulk_ingest_status"] = "in_progress"
        metadata["bulk_ingest_started_at"] = _now_iso()
        metadata["ingest_sent_count"] = sent
        await _update(
            campaign_id,
            orchestrator_metadata=metadata,
            last_activity_at=_now_iso(),
        )
        try:
            result = await client.initiate_bulk_calls(
                **hooks.ingest_kwargs(
                    current,
                    from_number=from_number,
                    to_numbers=chunk,
                    handles=handles or None,
                )
            )
        except asyncio.CancelledError:
            metadata = hooks.metadata(await _load(campaign_id) or current)
            metadata["bulk_ingest_status"] = "uncertain"
            await _update(campaign_id, orchestrator_metadata=metadata)
            raise
        except Exception as exc:
            metadata["bulk_ingest_status"] = "failed"
            await _update(campaign_id, orchestrator_metadata=metadata)
            await _fail_submit(campaign_id, str(exc))
            raise

        if result.get("status") != "success":
            message = str(result.get("message") or "OBD ingest failed")
            metadata["bulk_ingest_status"] = "failed"
            await _update(campaign_id, orchestrator_metadata=metadata)
            await _fail_submit(campaign_id, message)
            raise RuntimeError(message)

        current = await _load(campaign_id) or current
        metadata = hooks.store_handles(
            hooks.metadata(current),
            result,
            from_number=from_number,
        )
        handles = dict(metadata.get("bulk_provider_handles") or {})
        sent += len(chunk)
        done = sent >= len(numbers)
        now = _now_iso()
        metadata["ingest_sent_count"] = sent
        metadata["bulk_ingest_status"] = "completed" if done else "in_progress"
        patch: dict[str, Any] = {
            "orchestrator_metadata": metadata,
            "processed_rows": 0 if done else sent,
            "last_activity_at": now,
            "source_last_synced_at": now,
        }
        if str(current.get("state") or "") != "paused":
            patch["state"] = "running"
            patch["source_sync_status"] = "completed" if done else "in_progress"
        await _update(campaign_id, **patch)
        await asyncio.to_thread(
            repo.append_campaign_log,
            campaign_id,
            level="info",
            event="obd_ingest_chunk",
            message=f"Submitted {sent} of {len(numbers)} numbers to the provider",
            details={"sent": sent, "total": len(numbers), "chunk_size": len(chunk)},
        )

    current = await _load(campaign_id) or {}
    metadata = hooks.metadata(current)
    metadata["bulk_ingest_status"] = "completed"
    metadata["ingest_sent_count"] = len(numbers)
    patch = {
        "orchestrator_metadata": metadata,
        "processed_rows": 0,
        "total_rows": len(numbers),
        "source_sync_status": "completed",
        "source_last_synced_at": _now_iso(),
        "last_activity_at": _now_iso(),
    }
    if str(current.get("state") or "") != "paused":
        patch["state"] = "running"
    await _update(campaign_id, **patch)
    logger.info("OBD submit complete campaign=%s numbers=%s", campaign_id, len(numbers))


async def refresh_obd_campaign_status(campaign_id: str) -> None:
    """Pull provider counters and complete the campaign when the provider is done."""
    campaign = await _load(campaign_id)
    if not campaign or not uses_direct_submit(campaign):
        return
    if campaign.get("state") not in ("running", "paused", "syncing"):
        return
    hooks = hooks_for(campaign)
    if hooks is None or not hooks.submitted(campaign):
        return

    provider = str(campaign.get("telephony_provider") or "").strip().lower()
    try:
        client = load_telephony_client(str(campaign["org_id"]), provider)
    except AgentTelephonyError as exc:
        logger.warning("OBD status client missing campaign=%s: %s", campaign_id, exc)
        return
    method = getattr(client, "get_obd_status", None)
    if not callable(method):
        return
    result = await method(metadata=hooks.metadata(campaign))
    if not isinstance(result, dict) or result.get("status") != "success":
        logger.warning(
            "OBD status poll failed campaign=%s: %s",
            campaign_id,
            (result or {}).get("message") if isinstance(result, dict) else result,
        )
        return

    statuses = result.get("statuses") if isinstance(result.get("statuses"), list) else []
    progress = hooks.status_progress(statuses)
    metadata = hooks.metadata(campaign)
    ingest_done = str(metadata.get("bulk_ingest_status") or "") == "completed"
    metadata["bulk_current_status"] = (
        progress["current_status"] or metadata.get("bulk_current_status")
    )
    metadata["bulk_status_counts"] = {
        "total_base_received": progress["received"],
        "total_call_initiated": progress["initiated"],
        "total_calls_not_connected": progress["not_connected"],
    }
    patch: dict[str, Any] = {
        "orchestrator_metadata": metadata,
        "failed_rows": progress["not_connected"],
        "last_activity_at": _now_iso(),
    }
    if ingest_done:
        patch["processed_rows"] = progress["initiated"]
        if progress["received"]:
            patch["total_rows"] = max(
                int(campaign.get("total_rows") or 0), progress["received"]
            )
    if (
        ingest_done
        and progress["terminal"]
        and str(campaign.get("state") or "") in ("running", "paused")
    ):
        patch["state"] = (
            "failed" if progress["current_status"] == "failed" else "completed"
        )
        patch["completed_at"] = _now_iso()
    await _update(campaign_id, **patch)
