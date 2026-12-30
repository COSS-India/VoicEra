"""Shared sandbox telephony end to end: which calls go out on the shared number,
"Call me", refusals, releasing lines at call end, the runtime's fallback, and
phone minutes billed from answer.

Uses the in-memory Mongo and the faked dial of the try-agent tests, and a real
Redis (``RTK_TEST_REDIS_URL``, db 15) for the line and phone-lock scripts.
"""

from __future__ import annotations

import asyncio
import os
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
import redis.asyncio as aioredis

from app.auth import create_access_token
from app.config import settings
from app.rbac import BOT_SERVICE_EMAIL
from app.services import auth_service, outbound_call_service, sandbox_limits, shared_telephony
from test_try_agent import client, phone  # noqa: F401 - fixtures

TEST_REDIS_URL = os.environ.get("RTK_TEST_REDIS_URL", "redis://:redissecret@localhost:6379/15")
SHARED = "+918000000202"
CALLEE = "+919876543210"


@pytest_asyncio.fixture(autouse=True)
async def _redis(monkeypatch):
    monkeypatch.setattr(settings, "REDIS_URL", TEST_REDIS_URL)
    monkeypatch.setattr(settings, "SANDBOX_LIMITS_ENABLED", True)
    monkeypatch.setattr(shared_telephony, "_client", None)
    r = aioredis.from_url(TEST_REDIS_URL, decode_responses=True)
    await r.flushdb()
    yield
    await r.flushdb()
    await r.aclose()
    monkeypatch.setattr(shared_telephony, "_client", None)


def _lock(phone_number: str) -> str | None:
    async def get():
        r = aioredis.from_url(TEST_REDIS_URL, decode_responses=True)
        try:
            return await r.get(f"tel:lock:{phone_number}")
        finally:
            await r.aclose()

    return asyncio.run(get())


def _member(secure_db, org_id: str, role: str = "super_admin") -> dict[str, str]:
    email = f"o@{org_id}.example"
    secure_db["Organizations"].insert_one({"org_id": org_id, "name": f"Org {org_id}", "status": "active"})
    secure_db["Memberships"].insert_one({"email": email, "org_id": org_id, "role": role})
    return {"Authorization": f"Bearer {create_access_token({'sub': email, 'org_id': org_id, 'role': role})}"}


def _bot(org_id: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token({'sub': BOT_SERVICE_EMAIL, 'org_id': org_id, 'role': 'admin'})}"}


def _agent(secure_db, org_id: str, agent_id: str = "a1", **extra) -> None:
    doc = {"org_id": org_id, "agent_id": agent_id, "name": "Agent", "agent_category": "websocket"}
    doc.update(extra)
    secure_db["Agents"].insert_one(doc)


def _call_me(client, headers, agent_id="a1", to=CALLEE):
    return client.post("/api/v1/sandbox/calls/test", json={"agent_id": agent_id, "to_number": to}, headers=headers)


# --- routing --------------------------------------------------------------------------------


def test_call_me_dials_any_agent_from_the_shared_number(client, secure_db, phone):
    headers = _member(secure_db, "sh1")
    _agent(secure_db, "sh1")  # a browser agent: no telephony of its own
    r = _call_me(client, headers, to="98765 43210")
    assert r.status_code == 201, r.text
    call_id = r.json()["call_id"]

    kwargs = phone.await_args.kwargs
    assert phone.await_args.args[0] == "plivo"
    assert kwargs["from_number"] == SHARED and kwargs["to_number"] == CALLEE
    assert kwargs["auth_id"] == settings.TRY_PHONE_AUTH_ID
    assert kwargs["dial_limits"] == {"time_limit": 180, "ring_timeout": 20}
    log = secure_db["CallLogs"].find_one({"call_id": call_id})
    assert log["platform_telephony"] is True and log["telephony_provider"] == "plivo"
    assert log["from_number"] == SHARED
    assert _lock(CALLEE)  # holds the phone until the call ends


def test_an_org_with_its_own_plivo_keeps_using_it(client, secure_db, phone):
    headers = _member(secure_db, "sh2")
    _agent(secure_db, "sh2", agent_category="telephony", telephony={"provider": "plivo"})
    auth_service.upsert_provider_auth("sh2", "plivo", {"auth_id": "MAOWNACCOUNT00000000", "auth_token": "own-token-000000000000000000000000"})
    r = client.post(
        "/api/v1/calls/outbound",
        json={"agent_id": "a1", "to_number": "+14155550123", "from_number": "+918000000999"},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    kwargs = phone.await_args.kwargs
    assert kwargs["auth_id"] == "MAOWNACCOUNT00000000" and kwargs["from_number"] == "+918000000999"
    assert kwargs["dial_limits"] is None
    assert not secure_db["CallLogs"].find_one({"call_id": r.json()["call_id"]}).get("platform_telephony")
    # "Call me" is only for the shared number.
    assert _call_me(client, headers).status_code == 422


def test_call_me_is_hidden_without_shared_telephony(client, secure_db, phone, monkeypatch):
    monkeypatch.setattr(settings, "SANDBOX_PHONE_NUMBER", "")
    headers = _member(secure_db, "sh3")
    _agent(secure_db, "sh3")
    assert _call_me(client, headers).status_code == 404
    monkeypatch.setattr(settings, "SANDBOX_PHONE_NUMBER", SHARED)
    monkeypatch.setattr(settings, "SANDBOX_LIMITS_ENABLED", False)
    assert _call_me(client, headers).status_code == 404


def test_the_preview_workspace_never_uses_the_shared_route(monkeypatch, phone):
    from app.services.try_agent import PREVIEW_ORG_ID

    agent = {"agent_category": "websocket"}
    assert outbound_call_service.uses_shared_number("any-org", agent)
    assert not outbound_call_service.uses_shared_number(PREVIEW_ORG_ID, agent)


# --- refusals and lines ---------------------------------------------------------------------


def test_refusals_are_409_with_a_code_and_dial_nothing(client, secure_db, phone):
    headers = _member(secure_db, "sh4")
    _agent(secure_db, "sh4")
    r = _call_me(client, headers, to="+14155550123")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "NUMBER_NOT_ALLOWED"
    assert _call_me(client, headers).status_code == 201
    r = _call_me(client, headers)  # same phone, call still going
    assert r.status_code == 409 and r.json()["detail"]["code"] == "ALREADY_CALLING"
    assert phone.await_count == 1
    # The outbound API refuses the same way.
    r = client.post("/api/v1/calls/outbound", json={"agent_id": "a1", "to_number": "+14155550123"}, headers=headers)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "NUMBER_NOT_ALLOWED"


def test_daily_phone_minutes_refuse_with_daily_limit(client, secure_db, phone):
    headers = _member(secure_db, "sh5")
    _agent(secure_db, "sh5")
    start = sandbox_limits.day_start() + timedelta(seconds=10)
    secure_db["CallLogs"].insert_one(
        {
            "call_id": "old", "org_id": "sh5", "call_type": "outbound", "status": "completed",
            "platform_telephony": True, "start_time_utc": start.isoformat(),
            "answered_at_utc": start.isoformat(),
            "end_time_utc": (start + timedelta(minutes=60)).isoformat(), "duration": 3600,
        }
    )
    r = _call_me(client, headers)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "DAILY_LIMIT"
    assert _lock(CALLEE) is None


def test_a_failed_dial_gives_the_line_and_phone_back(client, secure_db, phone):
    headers = _member(secure_db, "sh6")
    _agent(secure_db, "sh6")
    phone.side_effect = lambda provider, **kw: {"status": "error", "message": "carrier said no"}
    assert _call_me(client, headers).status_code == 502
    assert _lock(CALLEE) is None


def test_the_end_of_a_call_releases_its_line_and_phone(client, secure_db, phone):
    headers = _member(secure_db, "sh7")
    _agent(secure_db, "sh7")
    call_id = _call_me(client, headers).json()["call_id"]
    assert _lock(CALLEE)
    r = client.patch(f"/api/v1/calls/{call_id}", json={"end_time_utc": "2026-12-09T10:00:00+00:00"}, headers=_bot("sh7"))
    assert r.status_code == 200, r.text
    assert _lock(CALLEE) is None
    assert _call_me(client, headers).status_code == 201  # the phone can be called again


def test_answer_stamp_and_end_reason_are_accepted(client, secure_db, phone):
    headers = _member(secure_db, "sh8")
    _agent(secure_db, "sh8")
    call_id = _call_me(client, headers).json()["call_id"]
    r = client.patch(
        f"/api/v1/calls/{call_id}",
        json={"answered_at_utc": "2026-12-09T10:00:05+00:00", "end_reason": "LINES_BUSY"},
        headers=_bot("sh8"),
    )
    assert r.status_code == 200, r.text
    log = secure_db["CallLogs"].find_one({"call_id": call_id})
    assert log["answered_at_utc"] == "2026-12-09T10:00:05+00:00" and log["end_reason"] == "LINES_BUSY"


# --- runtime fallback ---------------------------------------------------------------------------


def test_the_runtime_fallback_apologises_and_hangs_up_live_shared_calls(client, secure_db, phone, monkeypatch):
    headers = _member(secure_db, "sh9")
    _agent(secure_db, "sh9")
    played = AsyncMock(return_value=True)
    monkeypatch.setattr(shared_telephony, "play_fallback_and_hangup", played)
    call_id = _call_me(client, headers).json()["call_id"]
    sid = secure_db["CallLogs"].find_one({"call_id": call_id})["provider_call_sid"]

    r = client.post(f"/api/v1/sandbox/calls/{call_id}/fallback", headers=_bot("sh9"))
    assert r.status_code == 202 and r.json() == {"played": True}
    played.assert_awaited_once_with(sid)

    secure_db["CallLogs"].update_one({"call_id": call_id}, {"$set": {"end_time_utc": "2026-12-09T10:00:00+00:00"}})
    assert client.post(f"/api/v1/sandbox/calls/{call_id}/fallback", headers=_bot("sh9")).json() == {"played": False}


def test_fallback_speaks_then_hangs_up(monkeypatch, phone):
    calls: list[str] = []

    class _Client:
        async def speak_on_call(self, sid, text):
            calls.append(f"speak:{sid}")
            return True

        async def hangup_call(self, sid):
            calls.append(f"hangup:{sid}")
            return True

    monkeypatch.setattr(shared_telephony, "platform_client", lambda: _Client())
    monkeypatch.setattr(shared_telephony, "_speech_seconds", lambda text: 0)
    assert asyncio.run(shared_telephony.play_fallback_and_hangup("sid-9"))
    assert calls == ["speak:sid-9", "hangup:sid-9"]
    monkeypatch.setattr(shared_telephony, "platform_client", lambda: (_ for _ in ()).throw(RuntimeError("down")))
    assert asyncio.run(shared_telephony.play_fallback_and_hangup("sid-9")) is False  # never raises


# --- phone minutes billed from answer ---------------------------------------------------------


def _shared_log(secure_db, org_id, *, answered_after=None, length=120, **extra):
    start = sandbox_limits.day_start() + timedelta(seconds=10)
    doc = {
        "call_id": f"l{secure_db['CallLogs'].count_documents({})}", "org_id": org_id, "call_type": "outbound",
        "status": "completed", "platform_telephony": True, "start_time_utc": start.isoformat(),
        "end_time_utc": (start + timedelta(seconds=length)).isoformat(), "duration": length,
    }
    if answered_after is not None:
        doc["answered_at_utc"] = (start + timedelta(seconds=answered_after)).isoformat()
    doc.update(extra)
    secure_db["CallLogs"].insert_one(doc)


def test_shared_calls_bill_from_answer_not_from_dial(client, secure_db):
    _shared_log(secure_db, "bm1", answered_after=20, length=120)  # rang 20 s, talked 100 s
    _shared_log(secure_db, "bm1", length=20, call_response="no_answer")  # only rang
    assert sandbox_limits.phone_seconds_today("bm1") == pytest.approx(100)


def test_shared_calls_that_voicemail_picked_up_cost_nothing(client, secure_db):
    _shared_log(secure_db, "bm4", answered_after=9, length=60, call_response="voicemail")
    assert sandbox_limits.phone_seconds_today("bm4") == 0


def test_shared_call_without_an_answer_stamp_falls_back_to_its_length(client, secure_db):
    _shared_log(secure_db, "bm2", length=90, call_response="answered")
    assert sandbox_limits.phone_seconds_today("bm2") == pytest.approx(90)


def test_own_number_calls_still_count_their_whole_length(client, secure_db):
    _shared_log(secure_db, "bm3", length=75, platform_telephony=False)
    assert sandbox_limits.phone_seconds_today("bm3") == pytest.approx(75)
