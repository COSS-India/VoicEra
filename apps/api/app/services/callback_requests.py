"""Callback requests ("Request a callback") for providers VoicEra doesn't provide (lead generation).

A signed-in member asks to be called back about a speech, voice, AI model or
telephony provider the platform doesn't offer yet. One open request per
organisation and provider. The contact number, if given, is kept only masked
plus a keyed hash (never the number itself). Platform admins list, summarise,
update and export the requests.
"""

from __future__ import annotations

import csv
import hashlib
import hmac
import io
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any

from app.config import settings
from app.database import get_database

COLLECTION = "CallbackRequests"
KINDS = ("asr", "tts", "llm", "telephony")
STATUSES = ("new", "contacted", "closed")
_OPEN = ("new", "contacted")
MAX_NOTE = 500


class CallbackRequestError(Exception):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


_ready: Any = None


def _col():
    global _ready
    db = get_database()
    if _ready is not db:
        db[COLLECTION].create_index([("org_id", 1), ("provider_id", 1), ("status", 1)], name="org_provider_status")
        db[COLLECTION].create_index([("created_at", -1)], name="created_recent")
        _ready = db
    return db[COLLECTION]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _phone_hash(e164: str) -> str:
    key = (settings.SECRET_KEY or "voicera-callback").encode()
    return hmac.new(key, f"callback-phone:{e164}".encode(), hashlib.sha256).hexdigest()


def _local_day(value: str) -> str:
    """The India-day (sandbox day) of an ISO timestamp, as YYYY-MM-DD."""
    try:
        at = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value[:10]
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return (at + timedelta(minutes=settings.SANDBOX_DAY_UTC_OFFSET_MINUTES)).date().isoformat()


def _view(doc: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": doc["request_id"],
        "org_id": doc.get("org_id"),
        "org_name": doc.get("org_name"),
        "requested_by": doc.get("requested_by"),
        "kind": doc.get("kind"),
        "provider_id": doc.get("provider_id"),
        "provider_name": doc.get("provider_name"),
        "note": doc.get("note"),
        "contact_phone_masked": doc.get("contact_phone_masked"),
        "status": doc.get("status"),
        "created_at": doc.get("created_at"),
        "updated_at": doc.get("updated_at"),
    }


def create(
    *,
    org_id: str,
    email: str,
    kind: str,
    provider_id: str,
    provider_name: str,
    note: str | None,
    contact_phone: str | None,
) -> tuple[dict[str, Any], bool]:
    """(the request, whether it is new). A repeat for the same organisation and
    provider while one is open returns the open one."""
    from apps.pii import mask_phone
    from app.services import org_service, outbound_call_service

    if kind not in KINDS:
        raise CallbackRequestError("Pick a speech, voice, AI model or telephony provider.", 422)
    provider_id = provider_id.strip().lower()
    if not provider_id:
        raise CallbackRequestError("Pick a provider.", 422)
    col = _col()
    existing = col.find_one({"org_id": org_id, "provider_id": provider_id, "status": {"$in": list(_OPEN)}}, {"_id": 0})
    if existing:
        return existing, False
    masked = phone_hash = None
    if contact_phone and contact_phone.strip():
        try:
            number = outbound_call_service._normalize_destination(contact_phone, field="contact phone")
        except outbound_call_service.OutboundCallError as exc:
            raise CallbackRequestError("Enter the phone number with the country code, like +91 98765 43210.", 422) from exc
        masked, phone_hash = mask_phone(number), _phone_hash(number)
    org = org_service.get_organisation(org_id) or {}
    now = _now().isoformat()
    doc = {
        "request_id": uuid.uuid4().hex,
        "org_id": org_id,
        "org_name": org.get("name") or org_id,
        "requested_by": email,
        "kind": kind,
        "provider_id": provider_id,
        "provider_name": provider_name.strip()[:120] or provider_id,
        "note": (note or "").strip()[:MAX_NOTE] or None,
        "contact_phone_masked": masked,
        "contact_phone_hash": phone_hash,
        "status": "new",
        "created_at": now,
        "updated_at": now,
    }
    col.insert_one(dict(doc))
    return doc, True


def mine(org_id: str) -> list[dict[str, Any]]:
    return [_view(d) for d in _col().find({"org_id": org_id}, {"_id": 0}).sort("created_at", -1).limit(500)]


def _filters(kind: str | None, provider: str | None, status: str | None) -> dict[str, Any]:
    query: dict[str, Any] = {}
    if kind:
        query["kind"] = kind
    if provider:
        query["provider_id"] = provider.strip().lower()
    if status:
        query["status"] = status
    return query


def list_requests(
    *, kind: str | None = None, provider: str | None = None, status: str | None = None, page: int = 1, page_size: int = 50
) -> dict[str, Any]:
    query = _filters(kind, provider, status)
    col = _col()
    total = col.count_documents(query)
    docs = col.find(query, {"_id": 0}).sort("created_at", -1).skip((page - 1) * page_size).limit(page_size)
    return {"items": [_view(d) for d in docs], "total": total, "page": page, "page_size": page_size}


def summary() -> dict[str, Any]:
    docs = list(_col().find({}, {"_id": 0, "kind": 1, "provider_id": 1, "provider_name": 1, "created_at": 1}))
    now = _now()
    week_ago = (now - timedelta(days=7)).isoformat()
    by_kind = Counter(str(d.get("kind")) for d in docs)
    providers: dict[tuple[str, str], dict[str, Any]] = {}
    for d in docs:
        key = (str(d.get("kind")), str(d.get("provider_id")))
        row = providers.setdefault(
            key, {"provider_id": key[1], "provider_name": d.get("provider_name") or key[1], "kind": key[0], "count": 0}
        )
        row["count"] += 1
    today = (now + timedelta(minutes=settings.SANDBOX_DAY_UTC_OFFSET_MINUTES)).date()
    days = [(today - timedelta(days=i)).isoformat() for i in range(29, -1, -1)]
    per_day = Counter(_local_day(str(d.get("created_at") or "")) for d in docs)
    return {
        "total": len(docs),
        "last_7_days": sum(1 for d in docs if str(d.get("created_at") or "") >= week_ago),
        "by_kind": {k: by_kind.get(k, 0) for k in KINDS},
        "by_provider": sorted(providers.values(), key=lambda r: (-r["count"], r["provider_name"])),
        "by_day": [{"date": day, "count": per_day.get(day, 0)} for day in days],
    }


def set_status(request_id: str, status: str, actor: str) -> dict[str, Any]:
    if status not in STATUSES:
        raise CallbackRequestError("Status must be new, contacted or closed.", 422)
    col = _col()
    result = col.update_one(
        {"request_id": request_id}, {"$set": {"status": status, "updated_at": _now().isoformat(), "updated_by": actor}}
    )
    if not result.matched_count:
        raise CallbackRequestError("Callback request not found.", 404)
    return _view(col.find_one({"request_id": request_id}, {"_id": 0}))


def _cell(value: Any) -> str:
    text = "" if value is None else str(value)
    # Spreadsheet formula injection: a cell starting with these is read as a formula.
    return f"'{text}" if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def export_csv(*, kind: str | None = None, provider: str | None = None, status: str | None = None) -> bytes:
    """Every matching request as CSV, UTF-8 with a BOM so Excel reads it as UTF-8."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["date", "organisation", "requested by", "kind", "provider", "note", "status"])
    for d in _col().find(_filters(kind, provider, status), {"_id": 0}).sort("created_at", -1):
        writer.writerow(
            [
                _cell(_local_day(str(d.get("created_at") or ""))),
                _cell(d.get("org_name")),
                _cell(d.get("requested_by")),
                _cell(d.get("kind")),
                _cell(d.get("provider_name")),
                _cell(d.get("note")),
                _cell(d.get("status")),
            ]
        )
    return ("﻿" + out.getvalue()).encode("utf-8")
