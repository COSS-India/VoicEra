"""Direct OBD campaign submit and status refresh."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from app.services.campaign.obd_submit import (
    refresh_obd_campaign_status,
    submit_obd_campaign,
)
from app.services.campaign.runner import campaign_runner_service
from apps.telephony.providers.vi import campaign as vi_campaign


def _campaign(**overrides: Any) -> dict[str, Any]:
    doc = {
        "campaign_id": "camp-vi-1",
        "org_id": "org-1",
        "agent_id": "agent-1",
        "telephony_provider": "vi",
        "from_number": "+919876543210",
        "source_id": "campaigns/org-1/list.csv",
        "state": "syncing",
        "total_rows": 0,
        "processed_rows": 0,
        "failed_rows": 0,
        "orchestrator_metadata": {"bulk_submit_mode": "direct", "obd_config": {}},
    }
    doc.update(overrides)
    return doc


@pytest.mark.asyncio
async def test_start_vi_campaign_enqueues_direct_submit() -> None:
    campaign = _campaign(state="created")
    with (
        patch(
            "app.services.campaign.runner.repo.get_campaign_by_id",
            return_value=campaign,
        ),
        patch("app.services.campaign.runner.repo.update_campaign") as update,
        patch(
            "app.services.campaign.runner.enqueue_job",
            new_callable=AsyncMock,
        ) as enqueue,
    ):
        await campaign_runner_service.start_campaign("camp-vi-1")

    assert update.call_args.kwargs["state"] == "syncing"
    assert update.call_args.kwargs["orchestrator_metadata"]["bulk_submit_mode"] == "direct"
    enqueue.assert_awaited_once()
    assert enqueue.await_args.args[1] == "camp-vi-1"


@pytest.mark.asyncio
async def test_submit_obd_campaign_ingests_in_packets() -> None:
    store = {"camp-vi-1": _campaign()}

    def _get(campaign_id: str) -> dict[str, Any]:
        return dict(store[campaign_id])

    def _update(campaign_id: str, **fields: Any) -> dict[str, Any]:
        store[campaign_id].update(fields)
        if "orchestrator_metadata" in fields:
            store[campaign_id]["orchestrator_metadata"] = dict(
                fields["orchestrator_metadata"]
            )
        return dict(store[campaign_id])

    client = AsyncMock()
    client.initiate_bulk_calls = AsyncMock(
        return_value={
            "status": "success",
            "provider_call_sid": "761022",
            "from_number": "919876543210",
            "provider_handles": {
                "campaign_ref_id": 761022,
                "campain_key": "camp-key",
            },
        }
    )

    with (
        patch("app.services.campaign.obd_submit.repo.get_campaign_by_id", side_effect=_get),
        patch("app.services.campaign.obd_submit.repo.update_campaign", side_effect=_update),
        patch("app.services.campaign.obd_submit.repo.append_campaign_log"),
        patch(
            "app.services.campaign.obd_submit.load_obd_numbers",
            new_callable=AsyncMock,
            return_value=["+919811111111", "+919822222222", "+919833333333"],
        ),
        patch(
            "app.services.campaign.obd_submit.load_telephony_client",
            return_value=client,
        ),
        patch.object(vi_campaign, "INGEST_PACKET_SIZE", 2),
    ):
        await submit_obd_campaign("camp-vi-1")

    assert client.initiate_bulk_calls.await_count == 2
    first = client.initiate_bulk_calls.await_args_list[0].kwargs
    second = client.initiate_bulk_calls.await_args_list[1].kwargs
    assert first["to_numbers"] == ["+919811111111", "+919822222222"]
    assert "existing_campain_key" not in first
    assert second["to_numbers"] == ["+919833333333"]
    assert second["existing_campain_key"] == "camp-key"
    meta = store["camp-vi-1"]["orchestrator_metadata"]
    assert meta["bulk_ingest_status"] == "completed"
    assert meta["ingest_sent_count"] == 3
    assert meta["bulk_obd_campaign_ids"] == ["761022"]
    assert store["camp-vi-1"]["state"] == "running"
    assert store["camp-vi-1"]["total_rows"] == 3


@pytest.mark.asyncio
async def test_submit_obd_campaign_resumes_from_checkpoint() -> None:
    store = {
        "camp-vi-1": _campaign(
            state="running",
            total_rows=3,
            processed_rows=2,
            orchestrator_metadata={
                "bulk_submit_mode": "direct",
                "ingest_sent_count": 2,
                "bulk_ingest_status": "in_progress",
                "bulk_provider_handles": {
                    "campaign_ref_id": 761022,
                    "campain_key": "camp-key",
                },
                "bulk_obd_campaign_ids": ["761022"],
            },
        )
    }

    def _get(campaign_id: str) -> dict[str, Any]:
        return dict(store[campaign_id])

    def _update(campaign_id: str, **fields: Any) -> dict[str, Any]:
        store[campaign_id].update(fields)
        return dict(store[campaign_id])

    client = AsyncMock()
    client.initiate_bulk_calls = AsyncMock(
        return_value={
            "status": "success",
            "provider_call_sid": "761022",
            "from_number": "919876543210",
            "provider_handles": {
                "campaign_ref_id": 761022,
                "campain_key": "camp-key",
            },
        }
    )

    with (
        patch("app.services.campaign.obd_submit.repo.get_campaign_by_id", side_effect=_get),
        patch("app.services.campaign.obd_submit.repo.update_campaign", side_effect=_update),
        patch("app.services.campaign.obd_submit.repo.append_campaign_log"),
        patch(
            "app.services.campaign.obd_submit.load_obd_numbers",
            new_callable=AsyncMock,
            return_value=["+919811111111", "+919822222222", "+919833333333"],
        ),
        patch(
            "app.services.campaign.obd_submit.load_telephony_client",
            return_value=client,
        ),
    ):
        await submit_obd_campaign("camp-vi-1")

    kwargs = client.initiate_bulk_calls.await_args.kwargs
    assert kwargs["to_numbers"] == ["+919833333333"]
    assert kwargs["existing_campain_key"] == "camp-key"


@pytest.mark.asyncio
async def test_refresh_obd_status_completes_when_provider_is_done() -> None:
    store = {
        "camp-vi-1": _campaign(
            state="running",
            total_rows=10,
            orchestrator_metadata={
                "bulk_submit_mode": "direct",
                "bulk_ingest_status": "completed",
                "bulk_obd_campaign_ids": ["761022"],
                "bulk_provider_handles": {"campain_key": "camp-key", "campaign_ref_id": 761022},
            },
        )
    }

    def _get(campaign_id: str) -> dict[str, Any]:
        return dict(store[campaign_id])

    def _update(campaign_id: str, **fields: Any) -> dict[str, Any]:
        store[campaign_id].update(fields)
        return dict(store[campaign_id])

    client = AsyncMock()
    client.get_obd_status = AsyncMock(
        return_value={
            "status": "success",
            "statuses": [
                {
                    "current_status": "Completed",
                    "total_base_received": 10,
                    "total_call_initiated": 10,
                    "total_calls_not_connected": 3,
                }
            ],
        }
    )

    with (
        patch("app.services.campaign.obd_submit.repo.get_campaign_by_id", side_effect=_get),
        patch("app.services.campaign.obd_submit.repo.update_campaign", side_effect=_update),
        patch(
            "app.services.campaign.obd_submit.load_telephony_client",
            return_value=client,
        ),
    ):
        await refresh_obd_campaign_status("camp-vi-1")

    assert store["camp-vi-1"]["processed_rows"] == 10
    assert store["camp-vi-1"]["failed_rows"] == 3
    assert store["camp-vi-1"]["state"] == "completed"
