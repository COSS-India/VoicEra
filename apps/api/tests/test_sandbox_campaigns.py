"""Sandbox campaigns on the shared number (BE-7)."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import asyncio
import os
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
import redis.asyncio as aioredis
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auth import get_current_user
from app.config import settings
from app.routers import campaign as campaign_router
from app.services import sandbox_telephony as st
from app.services.campaign import campaign_call_dispatcher as dispatcher_module
from app.services.campaign import sandbox_campaigns
from app.services.campaign.campaign_call_dispatcher import CampaignCallDispatcher

SHARED = "+918000000000"
TEST_REDIS_URL = os.environ.get("RTK_TEST_REDIS_URL", "redis://:redissecret@localhost:6379/15")


@pytest_asyncio.fixture(autouse=True)
async def _redis(monkeypatch):
    """The per-org start lock lives in Redis."""
    monkeypatch.setattr(settings, "REDIS_URL", TEST_REDIS_URL)
    monkeypatch.setattr(st, "_client", None)
    client = aioredis.from_url(TEST_REDIS_URL, decode_responses=True)
    await client.flushdb()
    yield
    await client.flushdb()
    await client.aclose()
    monkeypatch.setattr(st, "_client", None)


def _admin() -> dict[str, Any]:
    return {"email": "admin@example.com", "org_id": "org-1", "role": "admin"}


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    app.include_router(campaign_router.router, prefix="/api/v1")
    app.dependency_overrides[get_current_user] = _admin
    return TestClient(app)


@pytest.fixture
def sandbox_on():
    with patch("app.services.sandbox_telephony.settings.SANDBOX_SHARED_NUMBER", SHARED):
        yield


def _validation(n: int):
    rows = [[f"+9198765{i:05d}", f"Name {i}"] for i in range(n)]
    return type("VR", (), {"is_valid": True, "error": None, "headers": ["phone_number", "name"], "rows": rows})()


def _upload(client: TestClient, n: int):
    with (
        patch("app.routers.campaign.MinIOStorage") as storage_cls,
        patch("app.routers.campaign.get_sync_service") as sync_factory,
    ):
        storage_cls.return_value.put_object_bytes = AsyncMock()
        sync_factory.return_value = AsyncMock(validate_source=AsyncMock(return_value=_validation(n)))
        return client.post(
            "/api/v1/campaign/upload", files={"file": ("contacts.csv", b"phone_number\n1\n", "text/csv")}
        )


# --- row cap ---------------------------------------------------------------------


def test_upload_over_ten_rows_is_refused_with_the_count(client, sandbox_on):
    response = _upload(client, 31)
    assert response.status_code == 400
    detail = response.json()["detail"]
    assert detail["code"] == "TOO_MANY_ROWS"
    assert (detail["rows"], detail["max_rows"]) == (31, 10)
    assert "Remove 21 rows" in detail["message"]


def test_upload_of_ten_rows_is_accepted(client, sandbox_on):
    response = _upload(client, 10)
    assert response.status_code == 201
    assert response.json()["contact_rows"] == 10


def test_no_row_cap_without_sandbox_telephony(client):
    with patch("app.services.sandbox_telephony.settings.SANDBOX_SHARED_NUMBER", ""):
        assert _upload(client, 31).status_code == 201


# --- create and start --------------------------------------------------------------


def _create(client: TestClient, n: int = 5, captured: dict | None = None):
    captured = {} if captured is None else captured

    def _store(doc):
        captured.update(doc)
        return {**doc, "campaign_id": "camp-1", "state": "created", "created_at": "x", "updated_at": "x"}

    with (
        patch("app.routers.campaign.uses_platform_telephony", return_value=True),
        patch(
            "app.routers.campaign.agent_service.get_agent",
            return_value={"agent_id": "agent-1", "agent_category": "websocket"},
        ),
        patch("app.routers.campaign.get_sync_service") as sync_factory,
        patch("app.routers.campaign.repo.create_campaign", side_effect=_store),
        patch("app.routers.campaign.settings.SANDBOX_SHARED_NUMBER", SHARED),
    ):
        sync_factory.return_value = AsyncMock(validate_source=AsyncMock(return_value=_validation(n)))
        response = client.post(
            "/api/v1/campaign/create",
            json={"name": "Demo", "agent_id": "agent-1", "source_id": "campaigns/org-1/x.csv"},
        )
    return response, captured


def test_sandbox_campaign_uses_any_agent_and_the_shared_number(client, sandbox_on):
    response, captured = _create(client)
    assert response.status_code == 201
    assert captured["platform_telephony"] is True
    assert captured["telephony_provider"] == "plivo"
    assert captured["from_number"] == SHARED
    assert response.json()["platform_telephony"] is True


def test_sandbox_campaign_create_enforces_the_row_cap(client, sandbox_on):
    response, _ = _create(client, n=11)
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "TOO_MANY_ROWS"


def _start(client, other_state: str):
    campaigns = [
        {"campaign_id": "camp-1", "platform_telephony": True, "state": "created"},
        {"campaign_id": "camp-2", "platform_telephony": True, "state": other_state},
    ]
    started = AsyncMock()
    with (
        patch("app.routers.campaign.repo.get_campaign_for_org", return_value=campaigns[0]),
        patch("app.routers.campaign.repo.list_campaigns", return_value=campaigns),
        patch("app.routers.campaign.campaign_runner_service.start_campaign", AsyncMock()),
        patch("app.routers.campaign.sandbox_telephony.campaign_started", started),
    ):
        return client.post("/api/v1/campaign/camp-1/start"), started


def test_one_running_sandbox_campaign_per_org(client):
    response, started = _start(client, other_state="running")
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "CAMPAIGN_ALREADY_RUNNING"
    started.assert_not_awaited()


def test_starting_a_sandbox_campaign_joins_the_fair_share(client):
    response, started = _start(client, other_state="completed")
    assert response.status_code == 200
    started.assert_awaited_once_with("camp-1")


# --- dispatcher ------------------------------------------------------------------


def _runs(n: int) -> list[dict[str, Any]]:
    return [
        {"queued_run_id": f"q{i}", "source_uuid": f"row_{i}", "context_variables": {"phone_number": f"+9198765{i:05d}"}}
        for i in range(n)
    ]


async def _run_batch(outcomes: list[Any], n: int):
    """Process one platform batch where initiate_outbound_call yields ``outcomes`` in order."""
    campaign = {
        "campaign_id": "camp-1",
        "org_id": "org-1",
        "agent_id": "agent-1",
        "state": "running",
        "platform_telephony": True,
        "processed_rows": 0,
        "failed_rows": 0,
    }
    repo = MagicMock()
    repo.get_campaign_by_id.return_value = campaign
    repo.claim_queued_runs_for_processing.return_value = _runs(n)
    dial = AsyncMock(side_effect=outcomes)
    with (
        patch.object(dispatcher_module, "repo", repo),
        patch.object(dispatcher_module, "initiate_outbound_call", dial),
        patch.object(dispatcher_module.call_log_service, "update_call_log"),
        patch.object(dispatcher_module.sandbox_telephony, "campaign_heartbeat", AsyncMock()),
        patch.object(dispatcher_module.sandbox_telephony, "campaign_stopped", AsyncMock()) as stopped,
        patch.object(dispatcher_module, "PLATFORM_LINE_WAIT_SECONDS", 0.02),
        patch.object(dispatcher_module, "PLATFORM_LINE_POLL_SECONDS", 0.01),
        patch.object(CampaignCallDispatcher, "apply_rate_limit", AsyncMock()),
    ):
        count = await CampaignCallDispatcher().process_batch("camp-1")
    return count, repo, dial, stopped


def _updates(repo: MagicMock) -> dict[str, dict]:
    return {c.args[0]: c.kwargs for c in repo.update_queued_run.call_args_list}


@pytest.mark.asyncio
async def test_platform_batch_dials_with_the_campaign_share():
    count, repo, dial, _ = await _run_batch([{"call_id": "c0"}, {"call_id": "c1"}], 2)
    assert count == 2
    assert dial.await_args.kwargs["sandbox_campaign_id"] == "camp-1"
    assert "from_number" not in dial.await_args.kwargs  # no from-number pool
    assert _updates(repo)["q0"]["state"] == "processed"


@pytest.mark.asyncio
async def test_number_not_allowed_skips_the_row_with_the_reason():
    count, repo, _, _ = await _run_batch(
        [st.SandboxCallRefused(st.NUMBER_NOT_ALLOWED), {"call_id": "c1"}], 2
    )
    assert count == 1
    assert _updates(repo)["q0"]["state"] == "skipped"
    assert _updates(repo)["q0"]["skip_reason"] == "NUMBER_NOT_ALLOWED"


@pytest.mark.asyncio
async def test_daily_limit_pauses_the_campaign_and_requeues_the_rest():
    count, repo, dial, stopped = await _run_batch(
        [{"call_id": "c0"}, st.SandboxCallRefused(st.DAILY_LIMIT)], 3
    )
    assert count == 1
    assert dial.await_count == 2
    paused = [c.kwargs for c in repo.update_campaign.call_args_list if c.kwargs.get("state") == "paused"]
    assert paused and paused[0]["paused_reason"] == "DAILY_LIMIT" and paused[0]["resume_after"]
    stopped.assert_awaited_once_with("camp-1")
    repo.return_processing_queued_runs_without_call.assert_called_once_with(["q1", "q2"])


@pytest.mark.asyncio
async def test_lines_busy_waits_then_hands_the_batch_back():
    busy = st.SandboxCallRefused(st.LINES_BUSY)
    count, repo, dial, _ = await _run_batch([busy] * 50, 3)
    assert count == 0
    assert dial.await_count > 1  # it waited and retried
    repo.return_processing_queued_runs_without_call.assert_called_once_with(["q0", "q1", "q2"])


@pytest.mark.asyncio
async def test_already_calling_row_goes_back_to_the_queue():
    count, repo, _, _ = await _run_batch(
        [st.SandboxCallRefused(st.ALREADY_CALLING), {"call_id": "c1"}], 2
    )
    assert count == 1
    repo.return_processing_queued_runs_without_call.assert_called_once_with(["q0"])


# --- review fixes: start race, auto-resume, redial ---------------------------------


def test_start_is_refused_while_another_start_holds_the_org_lock(client):
    async def _hold():
        r = aioredis.from_url(TEST_REDIS_URL, decode_responses=True)
        await r.set("sandbox:campaign:startlock:org-1", "other", ex=15)
        await r.aclose()

    asyncio.run(_hold())
    response, started = _start(client, other_state="completed")
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "CAMPAIGN_ALREADY_RUNNING"
    started.assert_not_awaited()


@pytest.mark.asyncio
async def test_two_simultaneous_starts_only_one_runs():
    store = {
        "camp-1": {"campaign_id": "camp-1", "platform_telephony": True, "state": "created"},
        "camp-2": {"campaign_id": "camp-2", "platform_telephony": True, "state": "created"},
    }

    def _start_fn(cid):
        async def _go():
            await asyncio.sleep(0.05)  # widen the check-then-start window
            store[cid]["state"] = "syncing"
        return _go

    with (
        patch.object(sandbox_campaigns.repo, "list_campaigns", side_effect=lambda org: list(store.values())),
        patch.object(sandbox_campaigns.sandbox_telephony, "campaign_started", AsyncMock()),
    ):
        results = await asyncio.gather(
            sandbox_campaigns.guarded_start("org-1", "camp-1", _start_fn("camp-1")),
            sandbox_campaigns.guarded_start("org-1", "camp-2", _start_fn("camp-2")),
            return_exceptions=True,
        )
    refused = [r for r in results if isinstance(r, sandbox_campaigns.CampaignAlreadyRunning)]
    assert len(refused) == 1
    assert sorted(c["state"] for c in store.values()) == ["created", "syncing"]


def _paused(cid: str, resume_after: datetime, **extra: Any) -> dict[str, Any]:
    doc = {
        "campaign_id": cid,
        "org_id": "org-1",
        "platform_telephony": True,
        "state": "paused",
        "paused_reason": "DAILY_LIMIT",
        "resume_after": resume_after.isoformat(),
    }
    doc.update(extra)
    return doc


async def _auto_resume(paused: list[dict[str, Any]], running: list[dict[str, Any]] | None = None):
    update = MagicMock()
    started = AsyncMock()
    with (
        patch.object(sandbox_campaigns.settings, "SANDBOX_SHARED_NUMBER", SHARED),
        patch.object(sandbox_campaigns.repo, "get_campaigns_by_status", return_value=paused),
        patch.object(sandbox_campaigns.repo, "list_campaigns", return_value=paused + (running or [])),
        patch.object(sandbox_campaigns.repo, "update_campaign", update),
        patch.object(sandbox_campaigns.sandbox_telephony, "campaign_started", started),
    ):
        resumed = await sandbox_campaigns.resume_due_campaigns()
    return resumed, update, started


@pytest.mark.asyncio
async def test_daily_limit_pause_resumes_after_the_reset():
    past = datetime.now(timezone.utc) - timedelta(minutes=1)
    resumed, update, started = await _auto_resume([_paused("camp-1", past)])
    assert resumed == ["camp-1"]
    update.assert_called_once_with("camp-1", state="running", paused_reason=None, resume_after=None)
    started.assert_awaited_once_with("camp-1")


@pytest.mark.asyncio
async def test_no_auto_resume_before_the_reset_or_for_manual_pauses():
    future = datetime.now(timezone.utc) + timedelta(hours=2)
    past = datetime.now(timezone.utc) - timedelta(minutes=1)
    resumed, update, _ = await _auto_resume(
        [_paused("camp-1", future), _paused("camp-2", past, paused_reason=None)]
    )
    assert resumed == []
    update.assert_not_called()


@pytest.mark.asyncio
async def test_auto_resume_waits_while_another_campaign_runs():
    past = datetime.now(timezone.utc) - timedelta(minutes=1)
    running = [{"campaign_id": "camp-9", "org_id": "org-1", "platform_telephony": True, "state": "running"}]
    resumed, update, _ = await _auto_resume([_paused("camp-1", past)], running)
    assert resumed == []
    update.assert_not_called()


def test_redial_of_a_sandbox_campaign_stays_on_the_shared_number(client, sandbox_on):
    parent = {
        "campaign_id": "camp-1",
        "org_id": "org-1",
        "agent_id": "agent-1",
        "telephony_provider": "plivo",
        "source_id": "src-1",
        "from_number": "+910000000000",
        "platform_telephony": True,
        "orchestrator_metadata": {"max_concurrency": 2},
    }
    created = MagicMock(side_effect=lambda doc: {**doc, "campaign_id": "camp-2", "state": "created"})
    with (
        patch("app.routers.campaign.repo.get_campaign_for_org", return_value=parent),
        patch("app.routers.campaign.repo.get_redial_candidates", return_value=[{"context_variables": {}}] * 3),
        patch("app.routers.campaign.repo.create_campaign", created),
        patch("app.routers.campaign.repo.bulk_create_queued_runs"),
        patch("app.routers.campaign.repo.update_campaign"),
        patch("app.routers.campaign.repo.get_campaign_by_id", return_value=None),
    ):
        response = client.post("/api/v1/campaign/camp-1/redial", json={"name": "Redial"})
    assert response.status_code == 201, response.text
    child = created.call_args.args[0]
    assert child["platform_telephony"] is True
    assert child["from_number"] == SHARED
    assert child["orchestrator_metadata"]["max_concurrency"] == 5
    assert child["orchestrator_metadata"]["parent_campaign_id"] == "camp-1"


def test_redial_of_a_sandbox_campaign_is_refused_when_sandbox_is_off(client):
    parent = {"campaign_id": "camp-1", "agent_id": "a", "source_id": "s", "platform_telephony": True}
    with (
        patch("app.services.sandbox_telephony.settings.SANDBOX_SHARED_NUMBER", ""),
        patch("app.routers.campaign.repo.get_campaign_for_org", return_value=parent),
        patch("app.routers.campaign.repo.get_redial_candidates", return_value=[{"context_variables": {}}]),
        patch("app.routers.campaign.repo.create_campaign") as created,
    ):
        response = client.post("/api/v1/campaign/camp-1/redial", json={"name": "Redial"})
    assert response.status_code == 409
    created.assert_not_called()
