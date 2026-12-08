"""Sandbox platform telephony: admission order, release, phone time (BE-4, BE-5).

Runs against a real Redis like test_limits.py, because the behaviour under test
is the Lua scripts. Point ``RTK_TEST_REDIS_URL`` at a scratch instance; only
db 15 is touched and flushed.
"""

from __future__ import annotations

import asyncio
import os
from datetime import datetime, timezone

import pytest
import pytest_asyncio
import redis.asyncio as aioredis

from app.config import settings
from app.services import sandbox_telephony as st
from app.services.limits import counters as counters_module

TEST_REDIS_URL = os.environ.get("RTK_TEST_REDIS_URL", "redis://:redissecret@localhost:6379/15")
PHONE = "+919876543210"


@pytest_asyncio.fixture(autouse=True)
async def _clean_redis():
    client = aioredis.from_url(TEST_REDIS_URL, decode_responses=True)
    await client.flushdb()
    yield
    await client.flushdb()
    await client.aclose()


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    monkeypatch.setattr(settings, "REDIS_URL", TEST_REDIS_URL)
    monkeypatch.setattr(settings, "SANDBOX_SHARED_NUMBER", "+918000000000")
    monkeypatch.setattr(settings, "SANDBOX_TELEPHONY_DAILY_SECONDS", 3600)
    monkeypatch.setattr(settings, "SANDBOX_TELEPHONY_MAX_CONCURRENT", 40)
    monkeypatch.setattr(settings, "SANDBOX_ORG_PHONE_CONCURRENCY", 6)
    monkeypatch.setattr(settings, "SANDBOX_CAMPAIGN_POOL", 30)
    monkeypatch.setattr(settings, "SANDBOX_CAMPAIGN_MAX_PER", 5)
    monkeypatch.setattr(st, "_client", None)
    monkeypatch.setattr(counters_module, "_sync_client", None)
    yield


def _phone(i: int) -> str:
    return f"+9198765{i:05d}"


async def _redis():
    return aioredis.from_url(TEST_REDIS_URL, decode_responses=True)


# --- numbers ---------------------------------------------------------------


@pytest.mark.parametrize(
    "raw",
    ["9876543210", "98765 43210", "098765-43210", "919876543210", "+91 98765 43210", "+919876543210"],
)
def test_indian_mobiles_are_normalised(raw):
    assert st.normalize_indian_mobile(raw) == PHONE


@pytest.mark.parametrize(
    "raw", ["", "12345", "+14155550123", "+911123456789", "5876543210", "1800123456", "+9198765432101"]
)
def test_other_numbers_are_refused(raw):
    with pytest.raises(st.SandboxCallRefused) as exc:
        st.normalize_indian_mobile(raw)
    assert exc.value.code == st.NUMBER_NOT_ALLOWED


# --- day key --------------------------------------------------------------


def test_phone_time_resets_at_midnight_ist():
    before = datetime(2026, 12, 7, 18, 29, tzinfo=timezone.utc)  # 23:59 IST
    after = datetime(2026, 12, 7, 18, 31, tzinfo=timezone.utc)  # 00:01 IST next day
    assert st.ist_day_key(before) == "20261207"
    assert st.ist_day_key(after) == "20261208"
    assert st.resets_at(before) == datetime(2026, 12, 7, 18, 30, tzinfo=timezone.utc)


# --- admission order and undo ------------------------------------------------


@pytest.mark.asyncio
async def test_number_check_comes_first_and_takes_nothing():
    with pytest.raises(st.SandboxCallRefused) as exc:
        await st.admit("org-1", "+14155550123")
    assert exc.value.code == st.NUMBER_NOT_ALLOWED
    assert await (await _redis()).dbsize() == 0


@pytest.mark.asyncio
async def test_one_active_call_per_phone():
    await st.admit("org-1", PHONE)
    with pytest.raises(st.SandboxCallRefused) as exc:
        await st.admit("org-2", PHONE)
    assert exc.value.code == st.ALREADY_CALLING


@pytest.mark.asyncio
async def test_daily_limit_refuses_and_releases_the_phone_lock():
    r = await _redis()
    await r.set(st.phone_time_key("org-1"), 3590)
    with pytest.raises(st.SandboxCallRefused) as exc:
        await st.admit("org-1", PHONE)
    assert exc.value.code == st.DAILY_LIMIT
    assert await r.get(f"tel:lock:{PHONE}") is None


@pytest.mark.asyncio
async def test_org_line_limit_is_six():
    for i in range(6):
        await st.admit("org-1", _phone(i))
    with pytest.raises(st.SandboxCallRefused) as exc:
        await st.admit("org-1", _phone(99))
    assert exc.value.code == st.LINES_BUSY
    r = await _redis()
    assert await r.get(f"tel:lock:{_phone(99)}") is None
    assert await r.zcard("tel:conc:sandbox") == 6


@pytest.mark.asyncio
async def test_sandbox_line_limit_is_forty():
    for i in range(40):
        await st.admit(f"org-{i // 6}", _phone(i))
    with pytest.raises(st.SandboxCallRefused) as exc:
        await st.admit("org-new", _phone(99))
    assert exc.value.code == st.LINES_BUSY


@pytest.mark.asyncio
async def test_concurrent_admissions_never_exceed_the_limit():
    results = await asyncio.gather(
        *[st.admit("org-1", _phone(i)) for i in range(20)], return_exceptions=True
    )
    admitted = [r for r in results if isinstance(r, st.PlatformAdmission)]
    assert len(admitted) == 6
    assert all(r.code == st.LINES_BUSY for r in results if isinstance(r, st.SandboxCallRefused))


@pytest.mark.asyncio
async def test_undo_gives_everything_back():
    admission = await st.admit("org-1", PHONE)
    await st.undo(admission)
    r = await _redis()
    assert await r.get(f"tel:lock:{PHONE}") is None
    assert await r.zcard("tel:conc:org:org-1") == 0
    await st.admit("org-1", PHONE)  # can call again


# --- release at call end (BE-5) --------------------------------------------------


@pytest.mark.asyncio
async def test_release_is_idempotent():
    admission = await st.admit("org-1", PHONE)
    await st.bind(admission, "call-1")
    assert await st.release_call("call-1") is True
    assert await st.release_call("call-1") is False  # duplicate webhook
    r = await _redis()
    assert await r.get(f"tel:lock:{PHONE}") is None
    assert await r.zcard("tel:conc:sandbox") == 0
    assert await st.undo(admission) is None  # bound admissions are not undone


@pytest.mark.asyncio
async def test_release_does_not_drop_a_newer_calls_phone_lock():
    first = await st.admit("org-1", PHONE)
    await st.bind(first, "call-1")
    r = await _redis()
    await r.set(f"tel:lock:{PHONE}", "someone-else")  # lock re-taken after expiry
    await st.release_call("call-1")
    assert await r.get(f"tel:lock:{PHONE}") == "someone-else"


@pytest.mark.asyncio
async def test_bind_failure_after_dialling_keeps_the_lines(monkeypatch):
    """The phone may already be ringing: a failed bind must not free the
    lines or the phone lock, and must not fail the call."""
    admission = await st.admit("org-1", PHONE)

    class _Broken:
        def pipeline(self):
            raise ConnectionError("redis down")

    real = st._redis

    async def _broken_redis():
        return _Broken()

    monkeypatch.setattr(st, "_redis", _broken_redis)
    await st.bind(admission, "call-1")  # does not raise
    monkeypatch.setattr(st, "_redis", real)

    assert admission.bound is True
    assert await st.undo(admission) is None
    r = await _redis()
    assert await r.get(f"tel:lock:{PHONE}") is not None
    assert await r.zcard("tel:conc:org:org-1") == 1


@pytest.mark.asyncio
async def test_release_of_unknown_call_is_a_no_op():
    assert await st.release_call("never-placed") is False


def test_phone_time_accumulates_per_org_and_day():
    st.add_phone_time_sync("org-1", 120.5)
    st.add_phone_time_sync("org-1", 30)

    async def used():
        return await st.phone_time_used("org-1")

    assert asyncio.run(used()) == pytest.approx(150.5)


# --- campaigns: fair share and pool --------------------------------------------


@pytest.mark.parametrize(
    ("running", "share"), [(0, 5), (1, 5), (6, 5), (10, 3), (15, 2), (30, 1), (40, 1)]
)
def test_fair_share(running, share):
    assert st.fair_share(running) == share


@pytest.mark.asyncio
async def test_campaign_calls_take_their_share_and_the_pool():
    await st.campaign_started("c-1")
    for i in range(5):
        await st.admit("org-1", _phone(i), campaign_id="c-1")
    with pytest.raises(st.SandboxCallRefused) as exc:
        await st.admit("org-1", _phone(50), campaign_id="c-1")
    assert exc.value.code == st.LINES_BUSY
    # The org's sixth line is still free for a Call me test.
    await st.admit("org-1", _phone(60))


@pytest.mark.asyncio
async def test_campaigns_never_take_more_than_the_pool():
    for c in range(10):
        await st.campaign_started(f"c-{c}")
    admitted = 0
    for c in range(10):
        for i in range(5):
            try:
                await st.admit(f"org-{c}", _phone(c * 10 + i), campaign_id=f"c-{c}")
                admitted += 1
            except st.SandboxCallRefused:
                pass
    assert admitted == 30  # 10 campaigns x share of 3
    r = await _redis()
    assert await r.zcard("tel:conc:campaign_pool") == 30
    await st.admit("org-new", _phone(999))  # Call me still connects


@pytest.mark.asyncio
async def test_stopped_or_silent_campaigns_leave_the_fair_share(monkeypatch):
    for c in range(10):
        await st.campaign_started(f"c-{c}")
    assert await st.campaign_share() == 3
    await st.campaign_stopped("c-0")
    r = await _redis()
    await r.zadd(st.RUNNING_CAMPAIGNS_KEY, {"c-1": 0})  # dispatcher died long ago
    assert await st.running_campaigns() == 8
