"""VI campaign ingest and report helpers."""

from __future__ import annotations

from apps.telephony.providers.vi.campaign import (
    as_campaign_phone,
    failed_report_phones,
    ingest_kwargs,
    is_direct_submit,
    next_packet,
    status_progress,
    store_handles,
)


def test_failed_report_phones_skips_connected() -> None:
    phones = failed_report_phones(
        [
            {"phone": "9823526077", "dial_status": "Connected"},
            {"phone": "9811100001", "dial_status": "Timeout"},
            {"phone": "+919811100001", "dial_status": "Busy"},
        ]
    )
    assert phones == ["+919811100001"]
    assert as_campaign_phone("9823526077") == "+919823526077"


def test_ingest_kwargs_append_to_existing_campaign() -> None:
    campaign = {
        "campaign_id": "c1abcdef-0000",
        "agent_id": "a1bcdef0-0000",
        "orchestrator_metadata": {
            "obd_config": {"description": "OBD window", "fromdate": "2026-10-15"},
            "bulk_provider_handles": {
                "campain_key": "camp-key",
                "campaign_ref_id": 761022,
            },
        },
    }
    first = ingest_kwargs(
        campaign,
        from_number="+919876543210",
        to_numbers=["+919811111111"],
        handles={},
    )
    second = ingest_kwargs(
        campaign,
        from_number="+919876543210",
        to_numbers=["+919822222222"],
    )
    assert "existing_campain_key" not in first
    assert second["existing_campain_key"] == "camp-key"
    assert second["campaign_ref_id"] == 761022
    assert second["fromdate"] == "2026-10-15"
    assert is_direct_submit(campaign) is False


def test_status_progress_requires_every_campaign_done() -> None:
    progress = status_progress(
        [
            {
                "current_status": "Completed",
                "total_base_received": 10,
                "total_call_initiated": 8,
                "total_calls_not_connected": 3,
            },
            {
                "current_status": "Running",
                "total_base_received": 5,
                "total_call_initiated": 2,
                "total_calls_not_connected": 1,
            },
        ]
    )
    assert progress["terminal"] is False
    assert progress["received"] == 15
    assert progress["initiated"] == 10
    assert progress["not_connected"] == 4

    metadata = store_handles(
        {},
        {
            "provider_call_sid": "761022",
            "from_number": "919876543210",
            "provider_handles": {"campaign_ref_id": 761022, "campain_key": "camp-key"},
        },
        from_number="+919876543210",
    )
    assert metadata["bulk_obd_campaign_ids"] == ["761022"]
    assert metadata["bulk_provider"] == "vi"


def test_next_packet_uses_provider_packet_size(monkeypatch) -> None:
    monkeypatch.setattr(
        "apps.telephony.providers.vi.campaign.INGEST_PACKET_SIZE",
        2,
    )
    numbers = ["a", "b", "c"]
    assert next_packet(numbers, 0) == ["a", "b"]
    assert next_packet(numbers, 2) == ["c"]
