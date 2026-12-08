"""Sandbox platform telephony: admission, release and phone-time accounting.

Every call placed on the platform's Plivo account (``platform_telephony``)
passes through :func:`admit` before it is dialled and :func:`release_call`
when it ends. These checks bound what the platform pays, so unlike
``call_admission`` they apply whether or not ``RATE_LIMIT_ENABLED`` is set,
and a Redis failure refuses the call rather than letting it through.

Admission, in order (BE-4); the first failure wins and undoes what the call
already took:

1. ``NUMBER_NOT_ALLOWED`` -- the destination is not an Indian mobile.
2. ``ALREADY_CALLING``    -- that phone already has a sandbox call in progress.
3. ``DAILY_LIMIT``        -- the org's phone time for today (IST) is used up.
4. ``LINES_BUSY``         -- no line free in the org's, the sandbox's or (for a
   campaign) the campaign pool's limit.

Redis keys:

``tel:lock:{e164}``        one active call per phone (``SET NX EX``)
``tel:conc:{scope}``       sorted sets of in-progress call slots, one per limit
``tel:call:{call_id}``     what :func:`release_call` must undo for a call
``usage:tel:{org}:{day}``  phone seconds used per org per IST day
``sandbox:campaigns:running``  campaigns currently dialling (fair share), a
                           sorted set scored by last heartbeat so a crashed
                           dispatcher's campaign drops out on its own
"""

from __future__ import annotations

import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import redis.asyncio as aioredis

from app.config import settings

logger = logging.getLogger(__name__)

NUMBER_NOT_ALLOWED = "NUMBER_NOT_ALLOWED"
ALREADY_CALLING = "ALREADY_CALLING"
DAILY_LIMIT = "DAILY_LIMIT"
LINES_BUSY = "LINES_BUSY"

_MESSAGES = {
    NUMBER_NOT_ALLOWED: "Enter an Indian mobile number.",
    ALREADY_CALLING: "This number already has a sandbox call in progress.",
    DAILY_LIMIT: "Today's sandbox phone time is used up.",
    LINES_BUSY: "All sandbox lines are busy. Try again in a minute.",
}

IST = timezone(timedelta(hours=5, minutes=30))

# A call starting with less phone time than this left is refused: starting a
# call that is cut off a few seconds later is worse than a clean refusal.
_MIN_REMAINING_SECONDS = 30
# A slot older than this is a call whose end was never reported. Plivo ends
# every platform call within time_limit + ring_timeout, so this is generous.
_STALE_SLOT_SECONDS = 600
_KEY_TTL_SECONDS = 3600
_USAGE_TTL_SECONDS = 48 * 3600
RUNNING_CAMPAIGNS_KEY = "sandbox:campaigns:running"

# A running campaign that has not dialled for this long no longer counts
# towards the fair share (its dispatcher stopped without saying so).
_CAMPAIGN_HEARTBEAT_SECONDS = 600

_MOBILE_RE = re.compile(r"^\+91[6-9]\d{9}$")


class SandboxCallRefused(Exception):
    """A platform call refused by admission. ``code`` is one of the constants above."""

    def __init__(self, code: str, message: str | None = None) -> None:
        self.code = code
        self.message = message or _MESSAGES.get(code, code)
        self.status_code = 409
        super().__init__(self.message)

    def detail(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message}


@dataclass
class PlatformAdmission:
    """What :func:`admit` took for one call, to bind or undo."""

    org_id: str
    phone: str
    slot_id: str
    scopes: list[str] = field(default_factory=list)
    # Set once bound to a call: from then on only release_call frees it.
    bound: bool = False


def enabled() -> bool:
    return bool((settings.SANDBOX_SHARED_NUMBER or "").strip())


# --------------------------------------------------------------------------
# Day keys and phone numbers
# --------------------------------------------------------------------------


def ist_day_key(now: datetime | None = None) -> str:
    """IST calendar day as YYYYMMDD; sandbox phone time resets at midnight IST."""
    return (now or datetime.now(timezone.utc)).astimezone(IST).strftime("%Y%m%d")


def resets_at(now: datetime | None = None) -> datetime:
    """The next midnight IST, as an aware UTC datetime."""
    local = (now or datetime.now(timezone.utc)).astimezone(IST)
    midnight = (local + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight.astimezone(timezone.utc)


def phone_time_key(org_id: str, now: datetime | None = None) -> str:
    return f"usage:tel:{org_id}:{ist_day_key(now)}"


def normalize_indian_mobile(raw: str | None) -> str:
    """Return ``+91XXXXXXXXXX`` for an Indian mobile, else refuse.

    Accepts the forms people type: ``98765 43210``, ``098765-43210``,
    ``919876543210``, ``+91 98765 43210``. Landlines, short codes, premium
    and international numbers are refused.
    """
    digits = re.sub(r"[^\d+]", "", str(raw or ""))
    if digits.startswith("+"):
        candidate = digits
    elif len(digits) == 10:
        candidate = "+91" + digits
    elif len(digits) == 11 and digits.startswith("0"):
        candidate = "+91" + digits[1:]
    elif len(digits) == 12 and digits.startswith("91"):
        candidate = "+" + digits
    else:
        candidate = digits
    if not _MOBILE_RE.match(candidate):
        raise SandboxCallRefused(NUMBER_NOT_ALLOWED)
    return candidate


# --------------------------------------------------------------------------
# Redis
# --------------------------------------------------------------------------

# Reserve a slot in every scope or in none. Returns 0 on success, else the
# 1-based index of the first full scope. ARGV: now, stale_cutoff, slot_id,
# then one limit per KEY.
_ACQUIRE = """
local now = tonumber(ARGV[1])
local cutoff = tonumber(ARGV[2])
local slot = ARGV[3]
for i, key in ipairs(KEYS) do
    redis.call('ZREMRANGEBYSCORE', key, 0, cutoff)
    if redis.call('ZCARD', key) >= tonumber(ARGV[3 + i]) then
        return i
    end
end
for _, key in ipairs(KEYS) do
    redis.call('ZADD', key, now, slot)
    redis.call('EXPIRE', key, tonumber(ARGV[3 + #KEYS + 1]))
end
return 0
"""

# Undo one admission: drop the slot from its scopes and the phone lock if it is
# still ours. KEYS[1] = lock key; ARGV: slot_id, then the scope keys.
_UNDO = """
local slot = ARGV[1]
for i = 2, #ARGV do
    redis.call('ZREM', ARGV[i], slot)
end
if redis.call('GET', KEYS[1]) == slot then
    redis.call('DEL', KEYS[1])
end
return 1
"""

# Release a bound call once. KEYS[1] = tel:call:{call_id}. Returns 1 the first
# time, 0 when there is nothing (left) to release -- repeated webhooks no-op.
_RELEASE = """
local data = redis.call('HGETALL', KEYS[1])
if #data == 0 then
    return 0
end
local h = {}
for i = 1, #data, 2 do
    h[data[i]] = data[i + 1]
end
for key in string.gmatch(h['scopes'] or '', '[^,]+') do
    redis.call('ZREM', key, h['slot'])
end
local lock = 'tel:lock:' .. (h['phone'] or '')
if redis.call('GET', lock) == h['slot'] then
    redis.call('DEL', lock)
end
redis.call('DEL', KEYS[1])
return 1
"""

_client: aioredis.Redis | None = None


async def _redis() -> aioredis.Redis:
    global _client
    if _client is None:
        _client = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
    return _client


def _scope_key(name: str) -> str:
    return f"tel:conc:{name}"


def fair_share(running_campaigns: int) -> int:
    """Calls at once per campaign: max(1, min(MAX_PER, floor(POOL / running)))."""
    running = max(1, int(running_campaigns))
    return max(1, min(settings.SANDBOX_CAMPAIGN_MAX_PER, settings.SANDBOX_CAMPAIGN_POOL // running))


def _scopes(org_id: str, campaign_id: str | None, share: int | None) -> list[tuple[str, int]]:
    scopes = [
        (_scope_key(f"org:{org_id}"), settings.SANDBOX_ORG_PHONE_CONCURRENCY),
        (_scope_key("sandbox"), settings.SANDBOX_TELEPHONY_MAX_CONCURRENT),
    ]
    if campaign_id:
        scopes.append((_scope_key("campaign_pool"), settings.SANDBOX_CAMPAIGN_POOL))
        scopes.append((_scope_key(f"campaign:{campaign_id}"), share or 1))
    return scopes


# --------------------------------------------------------------------------
# Admission and release
# --------------------------------------------------------------------------


async def phone_time_used(org_id: str) -> float:
    value = await (await _redis()).get(phone_time_key(org_id))
    return float(value) if value is not None else 0.0


async def admit(
    org_id: str,
    to_number: str,
    *,
    campaign_id: str | None = None,
) -> PlatformAdmission:
    """Run the BE-4 checks in order and reserve what the call needs.

    Raises :class:`SandboxCallRefused`. Nothing is left held on refusal.
    """
    phone = normalize_indian_mobile(to_number)
    slot_id = f"{int(time.time() * 1000)}_{uuid.uuid4().hex[:10]}"
    lock_key = f"tel:lock:{phone}"
    try:
        client = await _redis()
        locked = await client.set(lock_key, slot_id, nx=True, ex=settings.SANDBOX_PHONE_LOCK_SECONDS)
        if not locked:
            raise SandboxCallRefused(ALREADY_CALLING)
        try:
            used = await phone_time_used(org_id)
            if settings.SANDBOX_TELEPHONY_DAILY_SECONDS - used < _MIN_REMAINING_SECONDS:
                raise SandboxCallRefused(DAILY_LIMIT)

            share = None
            if campaign_id:
                share = fair_share(await running_campaigns())
            scopes = _scopes(org_id, campaign_id, share)
            now = time.time()
            full = await client.eval(
                _ACQUIRE,
                len(scopes),
                *[key for key, _ in scopes],
                now,
                now - _STALE_SLOT_SECONDS,
                slot_id,
                *[limit for _, limit in scopes],
                _KEY_TTL_SECONDS,
            )
            if int(full):
                raise SandboxCallRefused(LINES_BUSY)
        except BaseException:
            await client.eval(_UNDO, 1, lock_key, slot_id)
            raise
    except SandboxCallRefused as exc:
        logger.info("sandbox_tel.refused org_id=%s code=%s", org_id, exc.code)
        raise
    except Exception as exc:
        # Fail closed: these checks are what bound the platform's Plivo spend.
        logger.error("sandbox_tel.redis_error org_id=%s error=%s", org_id, exc)
        raise SandboxCallRefused(LINES_BUSY) from exc

    return PlatformAdmission(
        org_id=org_id, phone=phone, slot_id=slot_id, scopes=[key for key, _ in scopes]
    )


async def undo(admission: PlatformAdmission | None) -> None:
    """Give back an admission that never became a call (e.g. the dial failed)."""
    if admission is None or admission.bound:
        return
    try:
        await (await _redis()).eval(
            _UNDO, 1, f"tel:lock:{admission.phone}", admission.slot_id, *admission.scopes
        )
    except Exception as exc:
        logger.error("sandbox_tel.undo_failed org_id=%s error=%s", admission.org_id, exc)


async def bind(admission: PlatformAdmission, call_id: str) -> None:
    """Record what to release when ``call_id`` ends. Never raises.

    Called once the provider has accepted the dial, so the phone may already
    be ringing: the lines and phone lock must stay held even if this write
    fails. In that case they are not released at hangup but expire on their
    own (slots are reaped as stale, the phone lock has a TTL).
    """
    admission.bound = True
    key = f"tel:call:{call_id}"
    try:
        client = await _redis()
        pipe = client.pipeline()
        pipe.hset(
            key,
            mapping={
                "org": admission.org_id,
                "slot": admission.slot_id,
                "phone": admission.phone,
                "scopes": ",".join(admission.scopes),
            },
        )
        pipe.expire(key, _KEY_TTL_SECONDS)
        await pipe.execute()
    except Exception as exc:
        logger.error(
            "sandbox_tel.bind_failed call_id=%s error=%s (lines expire on their own)",
            call_id,
            exc,
        )


async def release_call(call_id: str) -> bool:
    """Free a platform call's lines and phone lock. Idempotent; never raises."""
    if not call_id:
        return False
    try:
        return bool(await (await _redis()).eval(_RELEASE, 1, f"tel:call:{call_id}"))
    except Exception as exc:
        logger.error("sandbox_tel.release_failed call_id=%s error=%s", call_id, exc)
        return False


def add_phone_time_sync(org_id: str, seconds: float) -> None:
    """Add a finished platform call's length to today's phone time (IST day).

    Synchronous because its caller, ``call_log_service.patch_call_log``, is.
    Never raises: a Redis failure must not break call finalisation.
    """
    try:
        from app.services.limits.counters import _get_sync_redis

        client = _get_sync_redis()
        key = phone_time_key(org_id)
        pipe = client.pipeline()
        pipe.incrbyfloat(key, float(seconds))
        pipe.expire(key, _USAGE_TTL_SECONDS, nx=True)
        pipe.execute()
    except Exception as exc:
        logger.error("sandbox_tel.usage_failed org_id=%s error=%s", org_id, exc)


# --------------------------------------------------------------------------
# Campaigns (fair share)
# --------------------------------------------------------------------------


async def campaign_heartbeat(campaign_id: str) -> None:
    """Mark a platform campaign as dialling now; call on start and every batch."""
    try:
        await (await _redis()).zadd(RUNNING_CAMPAIGNS_KEY, {campaign_id: time.time()})
    except Exception as exc:
        logger.error("sandbox_tel.campaign_heartbeat_failed campaign_id=%s error=%s", campaign_id, exc)


campaign_started = campaign_heartbeat


async def campaign_stopped(campaign_id: str) -> None:
    try:
        await (await _redis()).zrem(RUNNING_CAMPAIGNS_KEY, campaign_id)
    except Exception as exc:
        logger.error("sandbox_tel.campaign_stop_failed campaign_id=%s error=%s", campaign_id, exc)


async def running_campaigns() -> int:
    """Platform campaigns that dialled within the heartbeat window."""
    client = await _redis()
    await client.zremrangebyscore(RUNNING_CAMPAIGNS_KEY, 0, time.time() - _CAMPAIGN_HEARTBEAT_SECONDS)
    return int(await client.zcard(RUNNING_CAMPAIGNS_KEY))


async def campaign_share() -> int:
    """Current fair share for a running platform campaign."""
    return fair_share(await running_campaigns())
