"""Sandbox campaign lifecycle rules shared by the API and the orchestrator (BE-7).

- One running sandbox campaign per org, enforced under a short per-org Redis
  lock so two starts or resumes at the same moment cannot both pass.
- Campaigns paused for running out of daily phone time resume on their own
  once the day resets (midnight IST).
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Awaitable, Callable

from app.config import settings
from app.services import sandbox_telephony
from app.services.campaign import campaign_repository as repo

logger = logging.getLogger(__name__)

_LOCK_SECONDS = 15
_LOCK_KEY = "sandbox:campaign:startlock:{org_id}"
_RELEASE = """
if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) end
return 0
"""


class CampaignAlreadyRunning(Exception):
    """Another sandbox campaign in the org is running (or starting)."""


class CampaignLockUnavailable(Exception):
    """Redis could not be reached; refuse rather than risk two campaigns."""


@asynccontextmanager
async def org_start_lock(org_id: str) -> AsyncIterator[None]:
    """Serialize sandbox campaign starts/resumes within one org."""
    key = _LOCK_KEY.format(org_id=org_id)
    token = uuid.uuid4().hex
    try:
        client = await sandbox_telephony._redis()
        acquired = await client.set(key, token, nx=True, ex=_LOCK_SECONDS)
    except Exception as exc:
        logger.error("sandbox_campaign.lock_failed org_id=%s error=%s", org_id, exc)
        raise CampaignLockUnavailable() from exc
    if not acquired:
        # Another start/resume for this org is in flight right now.
        raise CampaignAlreadyRunning()
    try:
        yield
    finally:
        try:
            await client.eval(_RELEASE, 1, key, token)
        except Exception as exc:
            logger.warning("sandbox_campaign.unlock_failed org_id=%s error=%s", org_id, exc)


def other_running_campaign(org_id: str, campaign_id: str) -> bool:
    running = [
        c
        for c in repo.list_campaigns(org_id)
        if c.get("platform_telephony")
        and c.get("state") in ("running", "syncing")
        and str(c.get("campaign_id")) != campaign_id
    ]
    return len(running) >= int(settings.SANDBOX_MAX_ACTIVE_CAMPAIGNS)


async def guarded_start(
    org_id: str, campaign_id: str, start: Callable[[], Awaitable[None]]
) -> None:
    """Run ``start`` (which moves the campaign to running/syncing) only if no
    other sandbox campaign in the org is running, atomically per org."""
    async with org_start_lock(org_id):
        if await asyncio.to_thread(other_running_campaign, org_id, campaign_id):
            raise CampaignAlreadyRunning()
        await start()
    await sandbox_telephony.campaign_started(campaign_id)


def _due(campaign: dict[str, Any], now: datetime) -> bool:
    raw = campaign.get("resume_after")
    if not raw:
        return False
    try:
        at = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return False
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return at <= now


async def resume_due_campaigns(now: datetime | None = None) -> list[str]:
    """Resume sandbox campaigns paused for the daily limit once it has reset.

    A campaign whose org already has another one running stays paused and is
    retried on the next check. Returns the ids resumed.
    """
    if not sandbox_telephony.enabled():
        return []
    now = now or datetime.now(timezone.utc)
    paused = await asyncio.to_thread(repo.get_campaigns_by_status, ["paused"])
    resumed: list[str] = []
    for campaign in paused:
        if not campaign.get("platform_telephony"):
            continue
        if campaign.get("paused_reason") != sandbox_telephony.DAILY_LIMIT:
            continue
        if not _due(campaign, now):
            continue
        campaign_id = str(campaign["campaign_id"])
        org_id = str(campaign.get("org_id") or "")

        async def _resume(cid: str = campaign_id) -> None:
            await asyncio.to_thread(
                repo.update_campaign, cid, state="running", paused_reason=None, resume_after=None
            )

        try:
            await guarded_start(org_id, campaign_id, _resume)
        except (CampaignAlreadyRunning, CampaignLockUnavailable):
            continue
        except Exception as exc:
            logger.error("sandbox_campaign.auto_resume_failed campaign=%s error=%s", campaign_id, exc)
            continue
        logger.info("Sandbox campaign %s resumed after the daily reset", campaign_id)
        resumed.append(campaign_id)
    return resumed
