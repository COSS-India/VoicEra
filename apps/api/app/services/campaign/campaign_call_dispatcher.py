"""Rate-limited campaign call dispatch via existing outbound service."""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from datetime import datetime, timezone
from typing import Any

from app.config import settings
from app.services import call_log_service, sandbox_telephony
from app.services.sandbox_telephony import SandboxCallRefused
from app.services.call_concurrency import (
    CallConcurrencySlot,
    call_concurrency,
    rate_limiter,
)
from app.services.campaign import campaign_repository as repo
from app.services.campaign.errors import (
    ConcurrentSlotAcquisitionError,
    PhoneNumberPoolExhaustedError,
)
from app.services.outbound_call_service import OutboundCallError, initiate_outbound_call
from apps.telephony.registry import defers_call_log_to_stream

from app.services import agent_service, phone_number_service
from app.services.agent_telephony_service import (
    AgentTelephonyError,
    load_telephony_client,
)
from apps.telephony.phone_format import format_e164_for_call_log

logger = logging.getLogger(__name__)

CONCURRENT_SLOT_TIMEOUT = 120.0
# Sandbox campaigns: how long to wait for a free line before handing the rest
# of the batch back to the queue, and how often to look.
PLATFORM_LINE_WAIT_SECONDS = 120.0
PLATFORM_LINE_POLL_SECONDS = 3.0
# Minimum claim size. A bulk batch still claims every pending run.
BULK_CLAIM_FLOOR = 500
STATUS_POLL_SECS = int(os.environ.get("TELEPHONY_BULK_STATUS_POLL_SECS", "30"))
STATUS_POLL_MAX_ROUNDS = int(
    os.environ.get("TELEPHONY_BULK_STATUS_POLL_MAX_ROUNDS", "120")
)


def _client_supports_bulk(client: Any) -> bool:
    return callable(getattr(client, "initiate_bulk_calls", None))


class CampaignCallDispatcher:
    async def _resolve_from_numbers(
        self, org_id: str, agent_id: str, campaign: dict[str, Any]
    ) -> list[str]:
        override = campaign.get("from_number")
        if override:
            return [str(override)]
        numbers: list[str] = []
        try:
            agent = agent_service.get_agent(org_id, agent_id)
            linked = agent.get("linked_phone_number")
            if linked:
                numbers.append(str(linked))
        except Exception:
            pass
        for doc in phone_number_service.list_by_org(org_id):
            if doc.get("agent_id") == agent_id:
                num = doc.get("phone_number")
                if num and num not in numbers:
                    numbers.append(str(num))
        if numbers:
            return numbers
        # Optional client capability when no linked inventory (e.g. auth DNIs).
        provider = self._telephony_provider(campaign)
        if provider:
            try:
                client = load_telephony_client(org_id, provider)
            except AgentTelephonyError:
                pass
            else:
                fallback = getattr(client, "default_from_number", None)
                if callable(fallback):
                    dni = fallback()
                    if dni:
                        return [str(dni)]
        return numbers

    def _pool_scope(self, agent_id: str) -> str:
        return f"agent:{agent_id}"

    async def apply_rate_limit(self, org_id: str, rate_limit: int) -> None:
        while not await rate_limiter.acquire_token(org_id, rate_limit):
            await asyncio.sleep(0.05)

    async def acquire_concurrent_slot(
        self, org_id: str, campaign: dict[str, Any]
    ) -> CallConcurrencySlot:
        metadata = campaign.get("orchestrator_metadata") or {}
        max_concurrency = metadata.get("max_concurrency")
        scope_key = f"campaign:{campaign['campaign_id']}"
        try:
            return await call_concurrency.acquire_org_slot(
                org_id,
                source="campaign",
                timeout=CONCURRENT_SLOT_TIMEOUT,
                scope_key=scope_key,
                scope_max_concurrent=int(max_concurrency) if max_concurrency else None,
            )
        except Exception as exc:
            raise ConcurrentSlotAcquisitionError(str(exc)) from exc

    def _uses_exclusive_from_number_pool(self, numbers: list[str]) -> bool:
        """Rotate across CLIs when multiple numbers exist; a single CLI is shared."""
        return len(numbers) > 1

    async def acquire_from_number(
        self, org_id: str, agent_id: str, campaign: dict[str, Any]
    ) -> tuple[str | None, bool]:
        """Return (from_number, pool_managed). Single CLIs are reused concurrently."""
        pool_scope = self._pool_scope(agent_id)
        numbers = await self._resolve_from_numbers(org_id, agent_id, campaign)
        if not numbers:
            return None, False
        if not self._uses_exclusive_from_number_pool(numbers):
            return numbers[0], False
        await rate_limiter.initialize_from_number_pool(org_id, numbers, pool_scope)
        acquired = await rate_limiter.acquire_from_number(org_id, pool_scope)
        return acquired, True

    def _telephony_provider(self, campaign: dict[str, Any]) -> str:
        stored = str(campaign.get("telephony_provider") or "").strip().lower()
        if stored:
            return stored
        # Legacy campaigns created before telephony_provider was snapshotted.
        org_id = str(campaign["org_id"])
        agent_id = str(campaign["agent_id"])
        try:
            agent = agent_service.get_agent(org_id, agent_id)
        except Exception:
            return ""
        telephony = agent.get("telephony") or {}
        return str(telephony.get("provider") or "").strip().lower()

    async def process_batch(self, campaign_id: str, batch_size: int = 10) -> int:
        campaign = repo.get_campaign_by_id(campaign_id)
        if not campaign:
            raise ValueError(f"Campaign {campaign_id} not found")
        if campaign.get("state") != "running":
            logger.info("Campaign %s not running: %s", campaign_id, campaign.get("state"))
            return 0

        if campaign.get("platform_telephony"):
            return await self._process_platform_batch(campaign, batch_size)

        org_id = str(campaign["org_id"])
        agent_id = str(campaign["agent_id"])
        provider = self._telephony_provider(campaign)

        claim_limit = batch_size
        bulk_client = None
        if provider:
            try:
                bulk_client = load_telephony_client(org_id, provider)
            except AgentTelephonyError:
                bulk_client = None
            if bulk_client is not None and _client_supports_bulk(bulk_client):
                pending = repo.count_pending_queued_runs(
                    campaign_id,
                    datetime.now(timezone.utc).isoformat(),
                )
                claim_limit = max(batch_size, pending, BULK_CLAIM_FLOOR)

        queued_runs = repo.claim_queued_runs_for_processing(
            campaign_id,
            scheduled_before=datetime.now(timezone.utc),
            limit=claim_limit,
        )
        if not queued_runs:
            return 0

        if bulk_client is not None and _client_supports_bulk(bulk_client):
            return await self._process_bulk_batch(
                campaign, queued_runs, bulk_client
            )

        processed_count = 0
        processed_ids: set[str] = set()

        for queued_run in queued_runs:
            qid = str(queued_run["queued_run_id"])
            try:
                await self.apply_rate_limit(
                    org_id, int(campaign.get("rate_limit_per_second") or 1)
                )
                slot = await self.acquire_concurrent_slot(org_id, campaign)
                result = await self.dispatch_call(queued_run, campaign, slot)
                processed_patch: dict[str, Any] = {
                    "state": "processed",
                    "processed_at": datetime.now(timezone.utc).isoformat(),
                }
                if result.get("call_id"):
                    processed_patch["call_id"] = result["call_id"]
                repo.update_queued_run(qid, **processed_patch)
                processed_count += 1
                processed_ids.add(qid)
                current_processed = int(campaign.get("processed_rows") or 0) + 1
                repo.update_campaign(campaign_id, processed_rows=current_processed)
                campaign = repo.get_campaign_by_id(campaign_id) or campaign
            except asyncio.CancelledError:
                await self._return_unprocessed_claims(queued_runs, processed_ids)
                raise
            except PhoneNumberPoolExhaustedError:
                await self._return_unprocessed_claims(queued_runs, processed_ids)
                raise
            except ConcurrentSlotAcquisitionError:
                await self._return_unprocessed_claims(queued_runs, processed_ids)
                raise
            except Exception as exc:
                logger.warning("Error processing queued run %s: %s", qid, exc)
                repo.update_queued_run(
                    qid,
                    state="failed",
                    processed_at=datetime.now(timezone.utc).isoformat(),
                )

        return processed_count

    async def _process_platform_batch(
        self, campaign: dict[str, Any], batch_size: int
    ) -> int:
        """Sandbox campaign on the shared number (BE-7).

        Each call goes through sandbox admission with this campaign's fair
        share and a campaign-pool line, instead of the org slot and the
        from-number pool. A refused row is never dialled:

        - NUMBER_NOT_ALLOWED: row skipped with the reason.
        - DAILY_LIMIT: campaign paused until midnight IST; rows stay queued.
        - LINES_BUSY: wait for a line, then hand the rest back to the queue.
        - ALREADY_CALLING: that row goes back to the queue for a later batch.

        Live calls are never cut; a smaller share only stops new calls.
        """
        campaign_id = str(campaign["campaign_id"])
        org_id = str(campaign["org_id"])
        await sandbox_telephony.campaign_heartbeat(campaign_id)
        queued_runs = repo.claim_queued_runs_for_processing(
            campaign_id,
            scheduled_before=datetime.now(timezone.utc),
            limit=batch_size,
        )
        if not queued_runs:
            return 0

        processed_count = 0
        done_ids: set[str] = set()
        try:
            for queued_run in queued_runs:
                qid = str(queued_run["queued_run_id"])
                await self.apply_rate_limit(
                    org_id, int(campaign.get("rate_limit_per_second") or 1)
                )
                try:
                    result = await self._dial_platform_row(queued_run, campaign)
                except SandboxCallRefused as exc:
                    if exc.code == sandbox_telephony.NUMBER_NOT_ALLOWED:
                        repo.update_queued_run(
                            qid,
                            state="skipped",
                            skip_reason=exc.code,
                            processed_at=datetime.now(timezone.utc).isoformat(),
                        )
                        done_ids.add(qid)
                        failed = int(campaign.get("failed_rows") or 0) + 1
                        repo.update_campaign(campaign_id, failed_rows=failed)
                        campaign = repo.get_campaign_by_id(campaign_id) or campaign
                        continue
                    if exc.code == sandbox_telephony.DAILY_LIMIT:
                        repo.update_campaign(
                            campaign_id,
                            state="paused",
                            paused_reason=exc.code,
                            resume_after=sandbox_telephony.resets_at().isoformat(),
                        )
                        await sandbox_telephony.campaign_stopped(campaign_id)
                        logger.info("Sandbox campaign %s paused: daily phone time used", campaign_id)
                        break
                    if exc.code == sandbox_telephony.ALREADY_CALLING:
                        continue  # back to the queue with the other unfinished rows
                    break  # LINES_BUSY after waiting: try again next batch
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.warning("Error processing queued run %s: %s", qid, exc)
                    repo.update_queued_run(
                        qid,
                        state="failed",
                        processed_at=datetime.now(timezone.utc).isoformat(),
                    )
                    done_ids.add(qid)
                    continue

                processed_patch: dict[str, Any] = {
                    "state": "processed",
                    "processed_at": datetime.now(timezone.utc).isoformat(),
                }
                if result.get("call_id"):
                    processed_patch["call_id"] = result["call_id"]
                repo.update_queued_run(qid, **processed_patch)
                done_ids.add(qid)
                processed_count += 1
                current_processed = int(campaign.get("processed_rows") or 0) + 1
                repo.update_campaign(campaign_id, processed_rows=current_processed)
                campaign = repo.get_campaign_by_id(campaign_id) or campaign
                await sandbox_telephony.campaign_heartbeat(campaign_id)
        finally:
            await self._return_unprocessed_claims(queued_runs, done_ids)
        return processed_count

    async def _dial_platform_row(
        self, queued_run: dict[str, Any], campaign: dict[str, Any]
    ) -> dict[str, Any]:
        """Dial one row on the shared number, waiting a while for a free line."""
        org_id = str(campaign["org_id"])
        agent_id = str(campaign["agent_id"])
        campaign_id = str(campaign["campaign_id"])
        queued_run_id = str(queued_run["queued_run_id"])
        context = dict(queued_run.get("context_variables") or {})
        phone_number = str(context.get("phone_number") or "").strip()
        if not phone_number:
            raise ValueError(f"No phone number in queued run {queued_run_id}")
        variables = {k: v for k, v in context.items() if k != "phone_number"}
        variables.update(
            {
                "campaign_id": campaign_id,
                "source_uuid": queued_run.get("source_uuid"),
                "caller_number": settings.SANDBOX_SHARED_NUMBER,
                "called_number": phone_number,
                "direction": "outbound",
            }
        )
        waited = 0.0
        while True:
            try:
                result = await initiate_outbound_call(
                    org_id,
                    agent_id,
                    phone_number,
                    custom_variables=variables,
                    sandbox_campaign_id=campaign_id,
                )
                break
            except SandboxCallRefused as exc:
                if exc.code != sandbox_telephony.LINES_BUSY or waited >= PLATFORM_LINE_WAIT_SECONDS:
                    raise
                await asyncio.sleep(PLATFORM_LINE_POLL_SECONDS)
                waited += PLATFORM_LINE_POLL_SECONDS
        call_id = result.get("call_id")
        if call_id:
            call_log_service.update_call_log(
                str(call_id),
                {"campaign_id": campaign_id, "queued_run_id": queued_run_id},
            )
        return result

    async def _process_bulk_batch(
        self,
        campaign: dict[str, Any],
        queued_runs: list[dict[str, Any]],
        client: Any,
    ) -> int:
        """One provider bulk dial for all claimed runs."""
        org_id = str(campaign["org_id"])
        agent_id = str(campaign["agent_id"])
        campaign_id = str(campaign["campaign_id"])
        provider = self._telephony_provider(campaign)

        from_number, _pool_managed = await self.acquire_from_number(
            org_id, agent_id, campaign
        )
        if from_number is None:
            await self._return_unprocessed_claims(queued_runs, set())
            raise PhoneNumberPoolExhaustedError(organization_id=org_id)

        valid: list[tuple[dict[str, Any], str]] = []
        for queued_run in queued_runs:
            context = dict(queued_run.get("context_variables") or {})
            phone = str(context.get("phone_number") or "").strip()
            if not phone:
                repo.update_queued_run(
                    str(queued_run["queued_run_id"]),
                    state="failed",
                    processed_at=datetime.now(timezone.utc).isoformat(),
                )
                continue
            valid.append((queued_run, phone))

        if not valid:
            return 0

        to_numbers = [phone for _, phone in valid]
        metadata = dict(campaign.get("orchestrator_metadata") or {})
        obd_config = metadata.get("obd_config")
        if not isinstance(obd_config, dict):
            obd_config = {}
        bulk_kwargs: dict[str, Any] = {
            "from_number": from_number,
            "to_numbers": to_numbers,
            "name": f"campaign-{campaign_id[:8]}-{agent_id[:8]}",
            "description": str(
                obd_config.get("description") or f"VoicERA campaign {campaign_id}"
            ),
        }
        for key in (
            "fromdate",
            "todate",
            "fromtime",
            "totime",
            "dialtimeout",
            "retrycount",
            "retryintervalvalue",
            "retryintervaltype",
        ):
            if key in obd_config and obd_config[key] is not None:
                bulk_kwargs[key] = obd_config[key]
        if provider == "vi":
            handles = metadata.get("bulk_provider_handles")
            if isinstance(handles, dict):
                existing_key = str(handles.get("campain_key") or "").strip()
                if existing_key:
                    bulk_kwargs["existing_campain_key"] = existing_key
                    existing_ref = handles.get("campaign_ref_id")
                    if existing_ref is not None and str(existing_ref).strip():
                        bulk_kwargs["campaign_ref_id"] = existing_ref
        try:
            result = await client.initiate_bulk_calls(**bulk_kwargs)
        except Exception as exc:
            logger.error("Bulk campaign dial failed for %s: %s", campaign_id[:8], exc)
            await self._return_unprocessed_claims(queued_runs, set())
            raise OutboundCallError(str(exc), status_code=502) from exc

        if result.get("status") != "success":
            message = str(result.get("message") or "Bulk dial failed")
            for queued_run, _ in valid:
                repo.update_queued_run(
                    str(queued_run["queued_run_id"]),
                    state="failed",
                    processed_at=datetime.now(timezone.utc).isoformat(),
                )
            raise OutboundCallError(message, status_code=502)

        provider_call_sid = result.get("provider_call_sid")
        if provider_call_sid is not None:
            provider_call_sid = str(provider_call_sid).strip() or None
        provider_handles = result.get("provider_handles") or {}
        if not isinstance(provider_handles, dict):
            provider_handles = {}
        bulk_from = str(result.get("from_number") or from_number)
        now = datetime.now(timezone.utc).isoformat()

        metadata = dict(campaign.get("orchestrator_metadata") or {})
        metadata["bulk_provider_call_sid"] = provider_call_sid
        metadata["bulk_provider_handles"] = provider_handles
        metadata["bulk_from_number"] = bulk_from
        metadata["bulk_provider"] = provider
        metadata["bulk_current_status"] = "running"
        ref_id = provider_handles.get("campaign_ref_id")
        if ref_id is None:
            ref_id = provider_call_sid
        ref_id = str(ref_id or "").strip()
        if ref_id.isdigit():
            existing = [
                str(item).strip()
                for item in (metadata.get("bulk_obd_campaign_ids") or [])
                if str(item).strip()
            ]
            if ref_id not in existing:
                existing.append(ref_id)
            metadata["bulk_obd_campaign_ids"] = existing
        repo.update_campaign(campaign_id, orchestrator_metadata=metadata)

        processed_count = 0
        defer_log = defers_call_log_to_stream(provider)
        agent: dict[str, Any] = {}
        if not defer_log:
            try:
                agent = agent_service.get_agent(org_id, agent_id)
            except Exception:
                agent = {}

        for queued_run, phone in valid:
            qid = str(queued_run["queued_run_id"])
            # VI (and similar) register CallLogs when the media stream connects.
            if defer_log:
                repo.update_queued_run(
                    qid,
                    state="processed",
                    processed_at=now,
                )
                processed_count += 1
                continue

            context = dict(queued_run.get("context_variables") or {})
            call_id = str(uuid.uuid4())
            to_number = format_e164_for_call_log(phone)
            from_e164 = format_e164_for_call_log(bulk_from)

            variables = {k: v for k, v in context.items() if k != "phone_number"}
            variables.update(
                {
                    "campaign_id": campaign_id,
                    "source_uuid": queued_run.get("source_uuid"),
                    "caller_number": from_e164,
                    "called_number": to_number,
                    "direction": "outbound",
                    "bulk_provider_call_sid": provider_call_sid,
                }
            )

            call_doc: dict[str, Any] = {
                "call_id": call_id,
                "provider_call_sid": provider_call_sid,
                "org_id": org_id,
                "agent_id": agent_id,
                "agent_name": agent.get("name"),
                "call_type": "outbound",
                "status": "ringing",
                "call_response": "pending",
                "from_number": from_e164,
                "to_number": to_number,
                "telephony_provider": provider,
                "custom_variables": variables,
                "campaign_id": campaign_id,
                "queued_run_id": qid,
                "created_at": now,
                "updated_at": now,
                "start_time_utc": now,
                "end_time_utc": None,
                "duration": None,
                "recording_url": None,
                "transcript_url": None,
                "error_message": None,
            }
            call_log_service.create_call_log(call_doc)
            repo.update_queued_run(
                qid,
                state="processed",
                call_id=call_id,
                processed_at=now,
            )
            processed_count += 1

        current_processed = int(campaign.get("processed_rows") or 0) + processed_count
        repo.update_campaign(campaign_id, processed_rows=current_processed)

        if (
            (provider_call_sid is not None or provider_handles)
            and STATUS_POLL_MAX_ROUNDS > 0
            and callable(getattr(client, "get_bulk_status", None))
        ):
            asyncio.create_task(
                self._poll_bulk_campaign_status(
                    campaign_id,
                    client,
                    provider_call_sid=provider_call_sid,
                    provider_handles=provider_handles,
                )
            )

        return processed_count

    async def _poll_bulk_campaign_status(
        self,
        campaign_id: str,
        client: Any,
        *,
        provider_call_sid: Any,
        provider_handles: dict[str, Any],
    ) -> None:
        """Best-effort status polling; failures are logged only."""
        terminal = frozenset(
            {
                "completed",
                "complete",
                "finished",
                "expired",
                "cancelled",
                "failed",
            }
        )
        for round_idx in range(STATUS_POLL_MAX_ROUNDS):
            await asyncio.sleep(STATUS_POLL_SECS)
            campaign = repo.get_campaign_by_id(campaign_id)
            if not campaign or campaign.get("state") not in ("running", "completed"):
                return
            try:
                status_result = await client.get_bulk_status(
                    provider_call_sid=provider_call_sid,
                    provider_handles=provider_handles,
                )
            except Exception as exc:
                logger.warning(
                    "Bulk campaign status poll failed for %s: %s",
                    campaign_id[:8],
                    exc,
                )
                continue
            if status_result.get("status") != "success":
                continue
            state = str(status_result.get("state") or "").strip().lower()
            metadata = dict(campaign.get("orchestrator_metadata") or {})
            raw = status_result.get("raw")
            if isinstance(raw, dict):
                metadata["bulk_status_raw"] = {
                    k: v for k, v in raw.items() if not str(k).startswith("_")
                }
            metadata["bulk_current_status"] = state or metadata.get(
                "bulk_current_status"
            )
            repo.update_campaign(campaign_id, orchestrator_metadata=metadata)
            if state in terminal:
                logger.info(
                    "Bulk campaign %s terminal status=%s after %d polls",
                    campaign_id[:8],
                    state,
                    round_idx + 1,
                )
                return

    async def _return_unprocessed_claims(
        self,
        queued_runs: list[dict[str, Any]],
        processed_ids: set[str],
    ) -> None:
        ids = [
            str(q["queued_run_id"])
            for q in queued_runs
            if str(q["queued_run_id"]) not in processed_ids
        ]
        if ids:
            repo.return_processing_queued_runs_without_call(ids)

    async def dispatch_call(
        self,
        queued_run: dict[str, Any],
        campaign: dict[str, Any],
        concurrency_slot: CallConcurrencySlot,
    ) -> dict[str, Any]:
        org_id = str(campaign["org_id"])
        agent_id = str(campaign["agent_id"])
        campaign_id = str(campaign["campaign_id"])
        queued_run_id = str(queued_run["queued_run_id"])
        context = dict(queued_run.get("context_variables") or {})
        phone_number = str(context.get("phone_number") or "").strip()
        if not phone_number:
            raise ValueError(f"No phone number in queued run {queued_run_id}")

        from_number, pool_managed = await self.acquire_from_number(
            org_id, agent_id, campaign
        )
        if from_number is None:
            raise PhoneNumberPoolExhaustedError(organization_id=org_id)

        variables = {k: v for k, v in context.items() if k != "phone_number"}
        variables.update(
            {
                "campaign_id": campaign_id,
                "source_uuid": queued_run.get("source_uuid"),
                "caller_number": from_number,
                "called_number": phone_number,
                "direction": "outbound",
            }
        )
        pool_scope = self._pool_scope(agent_id)
        slot_bound = False
        call_id: str | None = None
        try:
            result = await initiate_outbound_call(
                org_id,
                agent_id,
                phone_number,
                from_number=from_number,
                custom_variables=variables,
            )
            raw_call_id = result.get("call_id")
            call_id = str(raw_call_id).strip() if raw_call_id else None
            if call_id:
                call_log_service.update_call_log(
                    call_id,
                    {"campaign_id": campaign_id, "queued_run_id": queued_run_id},
                )
                await call_concurrency.bind_call_slot(concurrency_slot, call_id)
                slot_bound = True
                if pool_managed:
                    await rate_limiter.store_call_from_number_mapping(
                        call_id, org_id, from_number, pool_scope
                    )
            else:
                # Stream-time CallLog providers (e.g. VI): no dial-time call_id
                # to bind; release the org slot after a successful dial.
                await call_concurrency.release_slot(concurrency_slot)
                if from_number and pool_managed:
                    await rate_limiter.release_from_number(
                        org_id, from_number, pool_scope
                    )
            return result
        except Exception:
            if slot_bound and call_id:
                await call_concurrency.release_call_slot(call_id)
            else:
                await call_concurrency.release_slot(concurrency_slot)
            if from_number and pool_managed:
                await rate_limiter.release_from_number(
                    org_id, from_number, pool_scope
                )
            raise

    async def release_call_slot(self, call_id: str) -> None:
        await call_concurrency.release_call_slot(call_id)
        mapping = await rate_limiter.get_call_from_number_mapping(call_id)
        if mapping:
            org_id, from_number, pool_scope = mapping
            await rate_limiter.release_from_number(org_id, from_number, pool_scope)
            await rate_limiter.delete_call_from_number_mapping(call_id)


campaign_call_dispatcher = CampaignCallDispatcher()
