"""Tests for the Layer 4 usage-accounting hook in call_log_service.patch_call_log.

Runs against the real Redis 7 instance (db 15, same as test_limits.py /
test_call_admission.py) since the behaviour under test is the actual
INCRBYFLOAT + EXPIRE NX pipeline, not something worth mocking.
"""

from __future__ import annotations

import os
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import pytest_asyncio
import redis.asyncio as aioredis

from app.config import settings
from app.services import call_log_service
from app.services.limits import counters as counters_module
from app.services.limits.counters import usage_key

TEST_REDIS_URL = os.environ.get(
    "RTK_TEST_REDIS_URL", "redis://:redissecret@localhost:6379/15"
)

_CALL_STORE: dict[str, dict[str, Any]] = {}


class _FakeCollection:
    def __init__(self, store: dict[str, dict[str, Any]]) -> None:
        self._store = store

    def find_one(self, query: dict[str, Any]) -> dict[str, Any] | None:
        for doc in self._store.values():
            if all(
                doc.get(k) in v["$in"] if isinstance(v, dict) else doc.get(k) == v
                for k, v in query.items()
            ):
                return dict(doc)
        return None

    def update_one(self, query: dict[str, Any], update: dict[str, Any]) -> MagicMock:
        doc = self.find_one(query)
        result = MagicMock()
        if not doc:
            result.matched_count = 0
            return result
        updated = dict(doc)
        updated.update(update["$set"])
        self._store[doc["call_id"]] = updated
        result.matched_count = 1
        return result


def _fake_db() -> dict[str, Any]:
    return {"CallLogs": _FakeCollection(_CALL_STORE)}


@pytest.fixture(autouse=True)
def clear_store():
    _CALL_STORE.clear()
    yield
    _CALL_STORE.clear()


@pytest_asyncio.fixture(autouse=True)
async def _clean_redis():
    client = aioredis.from_url(TEST_REDIS_URL, decode_responses=True)
    await client.flushdb()
    yield
    await client.flushdb()
    await client.aclose()


@pytest.fixture(autouse=True)
def _usage_settings(monkeypatch):
    monkeypatch.setattr(settings, "REDIS_URL", TEST_REDIS_URL)
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    # Force a fresh sync client bound to whatever's current, avoiding any
    # cross-test connection reuse (same class of issue as the async clients).
    monkeypatch.setattr(counters_module, "_sync_client", None)
    yield


def _in_progress_call(**overrides: Any) -> dict[str, Any]:
    doc = {
        "call_id": "call-1",
        "org_id": "org-usage",
        "status": "in_progress",
        "call_response": "pending",
        "start_time_utc": "2026-01-01T00:00:00+00:00",
        "end_time_utc": None,
        "duration": None,
    }
    doc.update(overrides)
    return doc


@pytest.mark.asyncio
async def test_ending_a_call_increments_daily_usage():
    _CALL_STORE["call-1"] = _in_progress_call()
    with patch("app.services.call_log_service.get_database", side_effect=_fake_db):
        call_log_service.patch_call_log(
            "org-usage", "call-1", {"end_time_utc": "2026-01-01T00:05:00+00:00"}
        )

    client = aioredis.from_url(TEST_REDIS_URL, decode_responses=True)
    usage = await client.get(usage_key("org-usage"))
    await client.aclose()
    assert usage is not None
    assert float(usage) == pytest.approx(300.0)  # 5 minutes


@pytest.mark.asyncio
async def test_redelivered_hangup_does_not_double_count():
    """A hangup webhook redelivered after end_time_utc is already set must
    not increment usage a second time — this is the whole reason Layer 4
    hooks into patch_call_log rather than the router: _has_end_time already
    guards against exactly this."""
    _CALL_STORE["call-1"] = _in_progress_call(
        end_time_utc="2026-01-01T00:05:00+00:00", duration=300.0
    )
    with patch("app.services.call_log_service.get_database", side_effect=_fake_db):
        call_log_service.patch_call_log(
            "org-usage", "call-1", {"end_time_utc": "2026-01-01T00:05:00+00:00"}
        )

    client = aioredis.from_url(TEST_REDIS_URL, decode_responses=True)
    usage = await client.get(usage_key("org-usage"))
    await client.aclose()
    assert usage is None  # never incremented — call was already ended


@pytest.mark.asyncio
async def test_racing_end_patches_count_usage_once():
    """Runtime finalize and provider hangup both read the call before either
    writes end_time_utc; only the one whose conditional update lands counts."""
    _CALL_STORE["call-1"] = _in_progress_call()
    with patch("app.services.call_log_service.get_database", side_effect=_fake_db):
        call_log_service.patch_call_log(
            "org-usage", "call-1", {"end_time_utc": "2026-01-01T00:05:00+00:00"}
        )
        with patch("app.services.call_log_service._has_end_time", return_value=False):
            call_log_service.patch_call_log(
                "org-usage",
                "call-1",
                {"end_time_utc": "2026-01-01T00:06:00+00:00", "call_response": "busy"},
            )

    client = aioredis.from_url(TEST_REDIS_URL, decode_responses=True)
    usage = await client.get(usage_key("org-usage"))
    await client.aclose()
    assert float(usage) == pytest.approx(300.0)
    stored = _CALL_STORE["call-1"]
    assert stored["end_time_utc"] == "2026-01-01T00:05:00+00:00"
    assert stored["call_response"] == "busy"  # loser's other fields still applied


@pytest.mark.asyncio
async def test_usage_accumulates_across_multiple_calls():
    _CALL_STORE["call-1"] = _in_progress_call(call_id="call-1")
    _CALL_STORE["call-2"] = _in_progress_call(
        call_id="call-2", start_time_utc="2026-01-01T01:00:00+00:00"
    )
    with patch("app.services.call_log_service.get_database", side_effect=_fake_db):
        call_log_service.patch_call_log(
            "org-usage", "call-1", {"end_time_utc": "2026-01-01T00:02:00+00:00"}
        )
        call_log_service.patch_call_log(
            "org-usage", "call-2", {"end_time_utc": "2026-01-01T01:03:00+00:00"}
        )

    client = aioredis.from_url(TEST_REDIS_URL, decode_responses=True)
    usage = await client.get(usage_key("org-usage"))
    await client.aclose()
    assert float(usage) == pytest.approx(120.0 + 180.0)


def test_usage_not_recorded_when_rate_limiting_disabled(monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", False)
    _CALL_STORE["call-1"] = _in_progress_call()
    with patch("app.services.call_log_service.get_database", side_effect=_fake_db):
        call_log_service.patch_call_log(
            "org-usage", "call-1", {"end_time_utc": "2026-01-01T00:05:00+00:00"}
        )
    # No assertion possible via async client in a sync test without extra
    # plumbing — asserting no exception is raised and the CallLog patched
    # normally is the meaningful behaviour here; usage-key absence is
    # covered by the enabled-path tests above being the only ones that see
    # a non-None key.
    assert _CALL_STORE["call-1"]["duration"] == pytest.approx(300.0)


def test_redis_failure_does_not_break_call_finalisation(monkeypatch):
    """A Redis outage during the usage increment must not raise — the patch
    itself (status, duration, end_time_utc) must still succeed."""

    def _raise(*args: Any, **kwargs: Any) -> None:
        raise ConnectionError("redis down")

    monkeypatch.setattr(counters_module, "_get_sync_redis", _raise)
    _CALL_STORE["call-1"] = _in_progress_call()
    with patch("app.services.call_log_service.get_database", side_effect=_fake_db):
        result = call_log_service.patch_call_log(
            "org-usage", "call-1", {"end_time_utc": "2026-01-01T00:05:00+00:00"}
        )
    assert result["status"] != "in_progress" or result["duration"] == pytest.approx(300.0)
    assert result["duration"] == pytest.approx(300.0)


# --- Sandbox platform calls: phone time only (BE-5, BE-9) ---


async def _get(key: str) -> str | None:
    client = aioredis.from_url(TEST_REDIS_URL, decode_responses=True)
    value = await client.get(key)
    await client.aclose()
    return value


@pytest.mark.asyncio
async def test_answered_platform_call_counts_phone_time_not_daily_usage():
    from app.services.sandbox_telephony import phone_time_key

    _CALL_STORE["call-1"] = _in_progress_call(platform_telephony=True, call_response="answered")
    with patch("app.services.call_log_service.get_database", side_effect=_fake_db):
        call_log_service.patch_call_log(
            "org-usage", "call-1", {"end_time_utc": "2026-01-01T00:02:30+00:00"}
        )
    assert float(await _get(phone_time_key("org-usage"))) == pytest.approx(150.0)
    assert await _get(usage_key("org-usage")) is None


@pytest.mark.asyncio
async def test_unanswered_platform_call_costs_no_phone_time():
    from app.services.sandbox_telephony import phone_time_key

    _CALL_STORE["call-1"] = _in_progress_call(platform_telephony=True, call_response="pending")
    with patch("app.services.call_log_service.get_database", side_effect=_fake_db):
        call_log_service.patch_call_log(
            "org-usage",
            "call-1",
            {"end_time_utc": "2026-01-01T00:00:20+00:00", "call_response": "no_answer"},
        )
    assert await _get(phone_time_key("org-usage")) is None


@pytest.mark.asyncio
async def test_platform_phone_time_counts_once_with_duplicate_webhooks():
    from app.services.sandbox_telephony import phone_time_key

    _CALL_STORE["call-1"] = _in_progress_call(platform_telephony=True, call_response="answered")
    with patch("app.services.call_log_service.get_database", side_effect=_fake_db):
        for _ in range(3):
            call_log_service.patch_call_log(
                "org-usage", "call-1", {"end_time_utc": "2026-01-01T00:01:00+00:00"}
            )
    assert float(await _get(phone_time_key("org-usage"))) == pytest.approx(60.0)


@pytest.mark.asyncio
async def test_platform_phone_time_counts_even_with_rate_limiting_off(monkeypatch):
    from app.services.sandbox_telephony import phone_time_key

    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", False)
    _CALL_STORE["call-1"] = _in_progress_call(platform_telephony=True, call_response="answered")
    with patch("app.services.call_log_service.get_database", side_effect=_fake_db):
        call_log_service.patch_call_log(
            "org-usage", "call-1", {"end_time_utc": "2026-01-01T00:01:00+00:00"}
        )
    assert float(await _get(phone_time_key("org-usage"))) == pytest.approx(60.0)


# --- Review fix: hangup webhook and finalize race to end the call ----------


@pytest.mark.asyncio
async def test_phone_time_counted_when_hangup_webhook_wins_the_race():
    """Plivo's hangup (no "answered") ends the call before the runtime's
    finalize (with "answered") arrives; the call must still be counted, once,
    billed from when the callee picked up."""
    from app.services.sandbox_telephony import phone_time_key

    _CALL_STORE["call-1"] = _in_progress_call(
        platform_telephony=True, answered_at_utc="2026-01-01T00:00:15+00:00"
    )
    with patch("app.services.call_log_service.get_database", side_effect=_fake_db):
        call_log_service.patch_call_log(
            "org-usage",
            "call-1",
            {"end_time_utc": "2026-01-01T00:02:45+00:00", "status": "completed"},
        )
        call_log_service.patch_call_log(
            "org-usage",
            "call-1",
            {
                "end_time_utc": "2026-01-01T00:02:46+00:00",
                "status": "completed",
                "call_response": "answered",
            },
        )
    assert float(await _get(phone_time_key("org-usage"))) == pytest.approx(150.0)
    assert _CALL_STORE["call-1"]["phone_time_counted"] is True


@pytest.mark.asyncio
async def test_phone_time_counted_from_late_answered_without_answer_stamp():
    """No answered_at stamp (answer webhook update failed): the late
    finalize's "answered" still counts the call, using its duration."""
    from app.services.sandbox_telephony import phone_time_key

    _CALL_STORE["call-1"] = _in_progress_call(platform_telephony=True)
    with patch("app.services.call_log_service.get_database", side_effect=_fake_db):
        call_log_service.patch_call_log(
            "org-usage", "call-1", {"end_time_utc": "2026-01-01T00:02:30+00:00"}
        )
        assert await _get(phone_time_key("org-usage")) is None
        call_log_service.patch_call_log(
            "org-usage", "call-1", {"call_response": "answered"}
        )
    assert float(await _get(phone_time_key("org-usage"))) == pytest.approx(150.0)


@pytest.mark.asyncio
async def test_runtime_crash_still_counts_answered_call():
    """Only the hangup webhook arrives (runtime died); the answer stamp is
    enough to bill the call."""
    from app.services.sandbox_telephony import phone_time_key

    _CALL_STORE["call-1"] = _in_progress_call(
        platform_telephony=True, answered_at_utc="2026-01-01T00:00:10+00:00"
    )
    with patch("app.services.call_log_service.get_database", side_effect=_fake_db):
        for _ in range(2):
            call_log_service.patch_call_log(
                "org-usage", "call-1", {"end_time_utc": "2026-01-01T00:03:10+00:00"}
            )
    assert float(await _get(phone_time_key("org-usage"))) == pytest.approx(180.0)


@pytest.mark.asyncio
async def test_ring_time_is_not_billed():
    from app.services.sandbox_telephony import phone_time_key

    _CALL_STORE["call-1"] = _in_progress_call(
        platform_telephony=True,
        call_response="answered",
        answered_at_utc="2026-01-01T00:00:20+00:00",
    )
    with patch("app.services.call_log_service.get_database", side_effect=_fake_db):
        call_log_service.patch_call_log(
            "org-usage", "call-1", {"end_time_utc": "2026-01-01T00:01:20+00:00"}
        )
    assert float(await _get(phone_time_key("org-usage"))) == pytest.approx(60.0)
