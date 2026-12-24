"""Vodafone Idea campaign ingest, status, and report helpers."""

from __future__ import annotations

from typing import Any, Mapping

from .auth_helpers import ViAuthError, format_dni_e164

PROVIDER = "vi"
SUBMIT_MODE = "direct"
INGEST_PACKET_SIZE = 100_000
TERMINAL_STATUSES = frozenset(
    {"completed", "complete", "finished", "expired", "cancelled", "failed"}
)
_CONFIG_KEYS = (
    "fromdate",
    "todate",
    "fromtime",
    "totime",
    "dialtimeout",
    "retrycount",
    "retryintervalvalue",
    "retryintervaltype",
)


def metadata(campaign: Mapping[str, Any]) -> dict[str, Any]:
    value = campaign.get("orchestrator_metadata")
    return dict(value) if isinstance(value, dict) else {}


def is_campaign(campaign: Mapping[str, Any]) -> bool:
    return str(campaign.get("telephony_provider") or "").strip().lower() == PROVIDER


def is_direct_submit(campaign: Mapping[str, Any]) -> bool:
    return str(metadata(campaign).get("bulk_submit_mode") or "") == SUBMIT_MODE


def uses_direct_path(campaign: Mapping[str, Any]) -> bool:
    return is_campaign(campaign) or is_direct_submit(campaign)


def next_packet(numbers: list[str], sent: int) -> list[str]:
    size = max(1, int(INGEST_PACKET_SIZE))
    start = max(0, sent)
    return numbers[start : start + size]


def submitted(campaign: Mapping[str, Any]) -> bool:
    meta = metadata(campaign)
    ids = meta.get("bulk_obd_campaign_ids")
    if isinstance(ids, list) and any(str(item).strip() for item in ids):
        return True
    handles = meta.get("bulk_provider_handles")
    if isinstance(handles, dict) and str(handles.get("campain_key") or "").strip():
        return True
    return str(meta.get("bulk_provider_call_sid") or "").strip().isdigit()


def as_campaign_phone(value: str) -> str:
    raw = str(value or "").strip()
    try:
        return format_dni_e164(raw)
    except ViAuthError:
        return raw


def failed_report_phones(rows: list[Mapping[str, Any]]) -> list[str]:
    """Unique not-connected numbers from a VI pull report."""
    seen: set[str] = set()
    phones: list[str] = []
    for row in rows:
        if str(row.get("dial_status") or "").strip().lower() == "connected":
            continue
        phone = as_campaign_phone(str(row.get("phone") or ""))
        if not phone or phone in seen:
            continue
        seen.add(phone)
        phones.append(phone)
    return phones


def ingest_kwargs(
    campaign: Mapping[str, Any],
    *,
    from_number: str,
    to_numbers: list[str],
    handles: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build one VI ingest request. Later packets reuse the same campaign key."""
    campaign_id = str(campaign["campaign_id"])
    agent_id = str(campaign["agent_id"])
    meta = metadata(campaign)
    obd_config = meta.get("obd_config")
    if not isinstance(obd_config, dict):
        obd_config = {}
    kwargs: dict[str, Any] = {
        "from_number": from_number,
        "to_numbers": to_numbers,
        "name": f"campaign-{campaign_id[:8]}-{agent_id[:8]}",
        "description": str(
            obd_config.get("description") or f"VoicERA campaign {campaign_id}"
        ),
    }
    for key in _CONFIG_KEYS:
        if key in obd_config and obd_config[key] is not None:
            kwargs[key] = obd_config[key]
    stored = handles if isinstance(handles, Mapping) else meta.get("bulk_provider_handles")
    if isinstance(stored, Mapping):
        existing_key = str(stored.get("campain_key") or "").strip()
        if existing_key:
            kwargs["existing_campain_key"] = existing_key
            existing_ref = stored.get("campaign_ref_id")
            if existing_ref is not None and str(existing_ref).strip():
                kwargs["campaign_ref_id"] = existing_ref
    return kwargs


def store_handles(
    meta: dict[str, Any],
    result: Mapping[str, Any],
    *,
    from_number: str,
) -> dict[str, Any]:
    provider_call_sid = result.get("provider_call_sid")
    if provider_call_sid is not None:
        provider_call_sid = str(provider_call_sid).strip() or None
    provider_handles = result.get("provider_handles") or {}
    if not isinstance(provider_handles, dict):
        provider_handles = {}
    if provider_call_sid:
        meta["bulk_provider_call_sid"] = provider_call_sid
    if provider_handles:
        meta["bulk_provider_handles"] = provider_handles
    meta["bulk_from_number"] = str(result.get("from_number") or from_number)
    meta["bulk_provider"] = PROVIDER
    meta["bulk_current_status"] = "running"
    ref_id = provider_handles.get("campaign_ref_id")
    if ref_id is None:
        ref_id = provider_call_sid
    ref_id = str(ref_id or "").strip()
    if ref_id.isdigit():
        existing = [
            str(item).strip()
            for item in (meta.get("bulk_obd_campaign_ids") or [])
            if str(item).strip()
        ]
        if ref_id not in existing:
            existing.append(ref_id)
        meta["bulk_obd_campaign_ids"] = existing
    return meta


def _sum_field(statuses: list[Mapping[str, Any]], key: str) -> int:
    total = 0
    for row in statuses:
        try:
            total += int(row.get(key) or 0)
        except (TypeError, ValueError):
            continue
    return total


def status_progress(statuses: list[Mapping[str, Any]]) -> dict[str, Any]:
    current_status = ""
    terminal = bool(statuses)
    for row in statuses:
        state = str(row.get("current_status") or "").strip().lower()
        if state:
            current_status = state
        if state not in TERMINAL_STATUSES:
            terminal = False
    return {
        "current_status": current_status,
        "terminal": terminal,
        "received": _sum_field(statuses, "total_base_received"),
        "initiated": _sum_field(statuses, "total_call_initiated"),
        "not_connected": _sum_field(statuses, "total_calls_not_connected"),
    }
