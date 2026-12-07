"""CallLogs collection CRUD for outbound and inbound call records."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from app.database import get_database
from app.utils.mongo_utils import prepare_mongo_response

logger = logging.getLogger(__name__)

COLLECTION = "CallLogs"


class CallLogNotFoundError(Exception):
    """Raised when a call log is missing for the organisation."""

    def __init__(self, call_id: str) -> None:
        self.call_id = call_id
        super().__init__(f"Call log not found: {call_id}")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _to_response(doc: dict[str, Any] | None) -> dict[str, Any] | None:
    if not doc:
        return None
    prepared = prepare_mongo_response(doc) or {}
    prepared.pop("_id", None)
    return prepared


def _has_end_time(doc: dict[str, Any]) -> bool:
    end_time = doc.get("end_time_utc")
    return bool(end_time and str(end_time).strip())


def _compute_duration_seconds(start_time_utc: str | None, end_time_utc: str) -> float | None:
    if not start_time_utc:
        return None
    try:
        start = datetime.fromisoformat(str(start_time_utc).replace("Z", "+00:00"))
        end = datetime.fromisoformat(str(end_time_utc).replace("Z", "+00:00"))
        return max(0.0, (end - start).total_seconds())
    except ValueError:
        return None


def _schedule_webhook(doc: dict[str, Any] | None) -> None:
    """Queue post-call work once the call is terminal (never raises).

    ``call_output`` is scheduled first so the webhook, which waits for it,
    sees it pending.
    """
    from app.services import call_webhook_service
    from app.services.call_output import service as call_output_service

    db = get_database()
    status = call_output_service.schedule_for_call(doc, db=db)
    if status and doc is not None:
        doc = {**doc, "call_output_status": status}
    call_webhook_service.schedule_for_call(doc, db=db)


def create_call_log(doc: dict[str, Any]) -> dict[str, Any]:
    """Insert a new CallLogs document."""
    get_database()[COLLECTION].insert_one(doc)
    logger.info(
        "CallLog created call_id=%s org=%s status=%s",
        doc.get("call_id"),
        doc.get("org_id"),
        doc.get("status"),
    )
    return _to_response(doc) or {}


def update_call_log(call_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    """Update fields on an existing call log by ``call_id``."""
    patch = dict(patch)
    patch["updated_at"] = _now_iso()
    result = get_database()[COLLECTION].update_one(
        {"call_id": call_id},
        {"$set": patch},
    )
    if result.matched_count == 0:
        raise CallLogNotFoundError(call_id)
    doc = get_database()[COLLECTION].find_one({"call_id": call_id})
    logger.info(
        "CallLog updated call_id=%s fields=%s",
        call_id,
        list(patch.keys()),
    )
    _schedule_webhook(doc)
    return _to_response(doc) or {}


def patch_call_log(org_id: str, call_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    """Update fields on a call log scoped to ``org_id``."""
    patch = dict(patch)
    doc = get_database()[COLLECTION].find_one({"org_id": org_id, "call_id": call_id})
    if not doc:
        raise CallLogNotFoundError(call_id)

    if doc.get("call_response") == "answered":
        patch.pop("call_response", None)
        patch.pop("status", None)

    # The answer time is set once, by whoever reports it first.
    if patch.get("answered_at_utc") is not None and doc.get("answered_at_utc"):
        patch.pop("answered_at_utc", None)

    end_time_utc = patch.get("end_time_utc")
    if end_time_utc is not None:
        if _has_end_time(doc):
            logger.debug("CallLog end_time already set call_id=%s", call_id)
            patch.pop("end_time_utc", None)
            patch.pop("duration", None)
        elif patch.get("duration") is None:
            # Duration counts from the answer, as the provider bills it, not from
            # when we dialled: ringing is not part of the call (campaign 1, 2026-12-02).
            since = patch.get("answered_at_utc") or doc.get("answered_at_utc") or doc.get("start_time_utc")
            computed = _compute_duration_seconds(since, str(end_time_utc))
            if computed is not None:
                patch["duration"] = computed

    if not patch:
        return _to_response(doc) or {}

    patch["updated_at"] = _now_iso()
    result = get_database()[COLLECTION].update_one(
        {"org_id": org_id, "call_id": call_id},
        {"$set": patch},
    )
    if result.matched_count == 0:
        raise CallLogNotFoundError(call_id)
    doc = get_database()[COLLECTION].find_one({"org_id": org_id, "call_id": call_id})
    logger.info(
        "CallLog patched call_id=%s org=%s fields=%s",
        call_id,
        org_id,
        list(patch.keys()),
    )
    _schedule_webhook(doc)
    return _to_response(doc) or {}


def patch_call_log_by_provider_sid(
    org_id: str,
    provider_call_sid: str,
    patch: dict[str, Any],
) -> dict[str, Any]:
    """Patch a call log located by provider call SID."""
    doc = get_call_log_by_provider_sid(org_id, provider_call_sid)
    if not doc:
        raise CallLogNotFoundError(provider_call_sid)
    call_id = str(doc.get("call_id") or "")
    if not call_id:
        raise CallLogNotFoundError(provider_call_sid)
    return patch_call_log(org_id, call_id, patch)


def transform_call_log_urls(
    doc: dict[str, Any],
    *,
    api_prefix: str = "/api/v1",
) -> dict[str, Any]:
    """Rewrite ``minio://`` artifact URLs to authenticated API proxy paths."""
    result = dict(doc)
    call_id = str(result.get("call_id") or "")
    if not call_id:
        return result
    if str(result.get("recording_url") or "").startswith("minio://"):
        result["recording_url"] = f"{api_prefix}/calls/{call_id}/recording"
    if str(result.get("transcript_url") or "").startswith("minio://"):
        result["transcript_url"] = f"{api_prefix}/calls/{call_id}/transcript"
    return result


def get_call_log(org_id: str, call_id: str) -> dict[str, Any]:
    """Fetch one call log scoped to ``org_id``."""
    doc = get_database()[COLLECTION].find_one(
        {"org_id": org_id, "call_id": call_id}
    )
    if not doc:
        raise CallLogNotFoundError(call_id)
    return _to_response(doc) or {}


def get_call_log_by_provider_sid(
    org_id: str,
    provider_call_sid: str,
) -> dict[str, Any] | None:
    """Fetch a call log by provider SID, or ``None`` if not found."""
    if not provider_call_sid:
        return None
    doc = get_database()[COLLECTION].find_one(
        {"org_id": org_id, "provider_call_sid": provider_call_sid}
    )
    return _to_response(doc)


def _list_query(org_id: str, *, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    query: dict[str, Any] = dict(extra or {})
    query["org_id"] = org_id
    return query


def _paginated_call_log_cursor(
    query: dict[str, Any],
    *,
    limit: int,
    offset: int,
):
    return (
        get_database()[COLLECTION]
        .find(query)
        .sort("created_at", -1)
        .skip(max(0, offset))
        .limit(max(1, min(limit, 500)))
    )


def _prepare_call_log_list(docs) -> list[dict[str, Any]]:
    from app.utils.mongo_utils import prepare_mongo_response_list

    return prepare_mongo_response_list(
        [{k: v for k, v in doc.items() if k != "_id"} for doc in docs]
    )


def call_list_filters(
    *,
    agent_id: str | None = None,
    campaign_id: str | None = None,
    status: str | None = None,
    call_response: str | None = None,
    call_type: str | None = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
) -> dict[str, Any]:
    """Build the Mongo filter for the call list.

    ``created_at`` is stored as a UTC ISO-8601 string, so the date bounds are
    normalised to UTC ISO strings and compared as strings. ``created_from`` is
    inclusive and ``created_to`` exclusive.
    """
    values = {
        "agent_id": agent_id,
        "campaign_id": campaign_id,
        "status": status,
        "call_response": call_response,
        "call_type": call_type,
    }
    query: dict[str, Any] = {
        key: value for key, value in values.items() if value is not None and str(value).strip()
    }
    created: dict[str, str] = {}
    if created_from is not None:
        created["$gte"] = _utc_iso(created_from)
    if created_to is not None:
        created["$lt"] = _utc_iso(created_to)
    if created:
        query["created_at"] = created
    return query


def _utc_iso(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def count_call_logs_by_org(org_id: str, *, filters: dict[str, Any] | None = None) -> int:
    """Count call logs for an organisation, optionally filtered."""
    return get_database()[COLLECTION].count_documents(_list_query(org_id, extra=filters))


def list_call_logs_by_org(
    org_id: str,
    *,
    limit: int = 50,
    offset: int = 0,
    filters: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """List call logs for an organisation, newest first, optionally filtered."""
    cursor = _paginated_call_log_cursor(
        _list_query(org_id, extra=filters),
        limit=limit,
        offset=offset,
    )
    return _prepare_call_log_list(cursor)


def list_call_logs_by_campaign(
    org_id: str,
    campaign_id: str,
    *,
    limit: int = 50,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """List call logs for a campaign scoped to ``org_id``."""
    cursor = _paginated_call_log_cursor(
        _list_query(org_id, extra={"campaign_id": campaign_id}),
        limit=limit,
        offset=offset,
    )
    return _prepare_call_log_list(cursor)


def _connection_rate(attempted: int, connected: int) -> float:
    if attempted <= 0:
        return 0.0
    return round((connected / attempted) * 100, 1)


def _model_usage_pipeline(stage: str) -> list[dict[str, Any]]:
    """Sub-pipeline (for use inside the analytics $facet) ranking models for
    one pipeline stage ("stt"/"tts"/"llm") by how many calls actually used
    them — via each call's agent_id joined against that agent's current
    model config — rather than by how many agents happen to be configured
    with it.

    ``config.models`` is language-keyed; we resolve the primary language stack.
    """
    stage_field = f"_primary_stack.{stage}_config"
    return [
        {"$match": {"agent_id": {"$ne": None}}},
        {"$group": {"_id": "$agent_id", "call_count": {"$sum": 1}}},
        {
            "$lookup": {
                "from": "Agents",
                "localField": "_id",
                "foreignField": "agent_id",
                "as": "agent",
            }
        },
        {"$unwind": "$agent"},
        {
            "$addFields": {
                "_primary_stack": {
                    "$getField": {
                        "field": "$agent.config.language.primary",
                        "input": "$agent.config.models",
                    }
                }
            }
        },
        {
            "$group": {
                "_id": {
                    "model": f"${stage_field}.model",
                    "provider": f"${stage_field}.provider",
                },
                "call_count": {"$sum": "$call_count"},
            }
        },
        {"$match": {"_id.model": {"$ne": None}}},
        {"$sort": {"call_count": -1}},
        {"$limit": 1},
    ]


def get_org_call_analytics(org_id: str) -> dict[str, Any]:
    """All-time call analytics for an organisation, plus a trailing-week trend.

    ``created_at`` is stored as an ISO-8601 UTC string (see ``_now_iso``), so
    lexicographic comparison against ISO cutoff strings sorts the same as
    chronological comparison — no ``$toDate`` conversion needed, matching the
    string-sort convention already used for ``created_at`` elsewhere in this
    module.
    """
    now = datetime.now(timezone.utc)
    this_week_start = (now - timedelta(days=7)).isoformat()
    last_week_start = (now - timedelta(days=14)).isoformat()

    connected_match = {"call_response": "answered"}

    pipeline = [
        {"$match": _list_query(org_id)},
        {
            "$facet": {
                "attempted": [{"$count": "count"}],
                "connected": [
                    {"$match": connected_match},
                    {
                        "$group": {
                            "_id": None,
                            "count": {"$sum": 1},
                            "total_duration": {"$sum": {"$ifNull": ["$duration", 0]}},
                            "average_duration": {"$avg": "$duration"},
                        }
                    },
                ],
                "by_agent": [
                    {
                        "$group": {
                            "_id": {"agent_id": "$agent_id", "agent_name": "$agent_name"},
                            "count": {"$sum": 1},
                        }
                    },
                    {"$sort": {"count": -1}},
                    {"$limit": 10},
                ],
                "this_week": [
                    {"$match": {"created_at": {"$gte": this_week_start}}},
                    {
                        "$group": {
                            "_id": None,
                            "attempted": {"$sum": 1},
                            "connected": {
                                "$sum": {"$cond": [{"$eq": ["$call_response", "answered"]}, 1, 0]}
                            },
                        }
                    },
                ],
                "last_week": [
                    {
                        "$match": {
                            "created_at": {"$gte": last_week_start, "$lt": this_week_start}
                        }
                    },
                    {
                        "$group": {
                            "_id": None,
                            "attempted": {"$sum": 1},
                            "connected": {
                                "$sum": {"$cond": [{"$eq": ["$call_response", "answered"]}, 1, 0]}
                            },
                        }
                    },
                ],
                **{
                    f"model_usage_{stage}": _model_usage_pipeline(stage)
                    for stage in ("stt", "tts", "llm")
                },
            }
        },
    ]
    result = next(iter(get_database()[COLLECTION].aggregate(pipeline)), {})

    attempted = int(next(iter(result.get("attempted") or []), {}).get("count") or 0)
    connected_row = next(iter(result.get("connected") or []), {})
    connected = int(connected_row.get("count") or 0)
    total_duration = float(connected_row.get("total_duration") or 0.0)
    average_duration = float(connected_row.get("average_duration") or 0.0)

    this_week = next(iter(result.get("this_week") or []), {})
    last_week = next(iter(result.get("last_week") or []), {})
    this_week_rate = _connection_rate(
        int(this_week.get("attempted") or 0), int(this_week.get("connected") or 0)
    )
    last_week_attempted = int(last_week.get("attempted") or 0)
    last_week_rate = _connection_rate(last_week_attempted, int(last_week.get("connected") or 0))
    trend_vs_last_week_pct = (
        round(this_week_rate - last_week_rate, 1) if last_week_attempted > 0 else None
    )

    agent_performance = [
        {
            "agent_id": (row.get("_id") or {}).get("agent_id"),
            "agent_name": (row.get("_id") or {}).get("agent_name"),
            "call_count": int(row.get("count") or 0),
        }
        for row in (result.get("by_agent") or [])
    ]

    model_usage = {}
    for stage in ("stt", "tts", "llm"):
        row = next(iter(result.get(f"model_usage_{stage}") or []), None)
        if row:
            model_usage[stage] = {
                "model": (row.get("_id") or {}).get("model"),
                "provider": (row.get("_id") or {}).get("provider"),
                "call_count": int(row.get("call_count") or 0),
            }

    return {
        "calls_attempted": attempted,
        "calls_connected": connected,
        "calls_failed": max(0, attempted - connected),
        "connection_rate": _connection_rate(attempted, connected),
        "total_duration_seconds": total_duration,
        "average_duration_seconds": average_duration,
        "trend_vs_last_week_pct": trend_vs_last_week_pct,
        "agent_performance": agent_performance,
        "model_usage": model_usage,
    }
