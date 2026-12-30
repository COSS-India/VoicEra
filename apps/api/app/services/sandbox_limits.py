"""Sandbox usage limits (sandbox.voicera.world): what every workspace gets, and
the checks that hold it to that.

* Organisations: SANDBOX_ORGS_PER_IP per IP address. The IP is recorded at
  sign-up as a keyed hash (``signup_ip_hash`` on the organisation), never as
  the address itself.
* Agents: no limit.
* Browser minutes: SANDBOX_TEST_MINUTES_PER_DAY of browser (web) calls per
  organisation (Package Builder browser tests count through ``billed_org_id``).
  Checked before every browser call starts; a call already running isn't cut
  off by it. The day starts at midnight India time (SANDBOX_DAY_UTC_OFFSET_MINUTES).
* Phone minutes: SANDBOX_PHONE_MINUTES_PER_DAY of telephony calls (outbound,
  inbound, campaign) per organisation, separate from the browser minutes
  (Package Builder phone tests count through ``billed_org_id``). Checked before
  every phone call; a campaign that runs out pauses (``paused_reason:
  sandbox_daily_limit``) instead of failing contacts.
* Call length: SANDBOX_MAX_CALL_SECONDS. The voice runtime ends a call at the
  agent's ``behaviour.call_timeout_seconds``; the agent config the runtime
  fetches is clamped to this (:func:`clamp_call_seconds`).
* Concurrency: SANDBOX_CONCURRENT_CALLS simultaneous calls (the campaign
  dispatcher holds slots; browser and single outbound calls are checked here).
* Campaigns: SANDBOX_CAMPAIGN_MAX_ROWS numbers each, SANDBOX_ACTIVE_CAMPAIGNS
  running at once.
* Knowledge base: text-based English PDFs up to KB_MAX_UPLOAD_BYTES each.
* Contact lists: CAMPAIGN_MAX_CSV_BYTES per file.

SANDBOX_LIMITS_ENABLED=false turns every check off (self-hosted installs).
"""

from __future__ import annotations

import hashlib
import hmac
import io
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from app.config import settings
from app.database import get_database

logger = logging.getLogger(__name__)

ORGS = "Organizations"
CALLS = "CallLogs"
LANGUAGES_LABEL = "11"
# A call with no end time older than this is treated as stale (the runtime
# missed its hangup), so it doesn't hold a concurrency slot or count minutes forever.
STALE_CALL = timedelta(hours=2)
_ENDED_STATUSES = ("completed", "failed", "busy", "no-answer", "no_answer", "canceled", "cancelled", "ended")
# Text a PDF must yield before it counts as text-based, and the share of its
# letters that must be Latin script before it counts as English.
_MIN_PDF_TEXT = 40
_MIN_ENGLISH_SHARE = 0.7
_PDF_PAGES_CHECKED = 8


class SandboxLimitError(Exception):
    def __init__(self, message: str, status_code: int = 429, code: str = "sandbox_limit") -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code


# Limits that last until the sandbox day ends (a campaign pauses on these).
DAILY_LIMITS = ("test_minutes", "phone_minutes")


def enabled() -> bool:
    return bool(settings.SANDBOX_LIMITS_ENABLED)


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- organisations per IP --------------------------------------------------------------


def ip_hash(ip: str) -> str:
    """Keyed hash of an IP address: comparable, not reversible without the server key."""
    key = (settings.SECRET_KEY or "voicera-sandbox").encode()
    return hmac.new(key, f"signup-ip:{ip.strip()}".encode(), hashlib.sha256).hexdigest()


def orgs_from_ip(ip: str | None) -> int:
    if not ip:
        return 0
    return get_database()[ORGS].count_documents({"signup_ip_hash": ip_hash(ip)})


def check_new_org(ip: str | None) -> None:
    """Refuse a new organisation when this IP address already created the limit."""
    limit = settings.SANDBOX_ORGS_PER_IP
    if not enabled() or limit <= 0 or not ip:
        return
    if orgs_from_ip(ip) >= limit:
        raise SandboxLimitError(
            f"This network has already created {limit} organisations, the sandbox limit. "
            "Sign in to one of them, or ask its Super admin to invite you.",
            status_code=429,
        )


def record_org_ip(org_id: str, ip: str | None) -> None:
    """Note which IP created the organisation (hashed), for the per-IP limit."""
    if not ip or not org_id:
        return
    get_database()[ORGS].update_one(
        {"org_id": org_id},
        {"$set": {"signup_ip_hash": ip_hash(ip), "signup_ip_recorded_at": _now().isoformat()}},
    )


# --- test minutes and concurrency ------------------------------------------------------


def day_start(now: datetime | None = None) -> datetime:
    """Midnight at the sandbox's offset (India by default), as a UTC datetime."""
    now = now or _now()
    offset = timedelta(minutes=settings.SANDBOX_DAY_UTC_OFFSET_MINUTES)
    local = now + offset
    return local.replace(hour=0, minute=0, second=0, microsecond=0) - offset


def _parse(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _org_calls(org_id: str) -> dict[str, Any]:
    # Phone test calls from the Package Builder run in the preview workspace and
    # are billed to the caller's organisation through billed_org_id.
    return {"$or": [{"org_id": org_id}, {"billed_org_id": org_id}]}


def _is_open(doc: dict[str, Any], now: datetime) -> bool:
    if doc.get("end_time_utc"):
        return False
    if str(doc.get("status") or "").lower() in _ENDED_STATUSES:
        return False
    started = _parse(doc.get("start_time_utc"))
    return bool(started and now - started < STALE_CALL)


def _seconds_today(org_id: str, call_type: dict[str, Any], now: datetime | None = None) -> float:
    """Seconds today of the organisation's calls matching ``call_type``: finished
    calls' durations plus the running time of open ones."""
    now = now or _now()
    since = day_start(now)
    total = 0.0
    for doc in get_database()[CALLS].find(
        {**_org_calls(org_id), "call_type": call_type, "start_time_utc": {"$gte": since.isoformat()}},
        {
            "duration": 1, "start_time_utc": 1, "end_time_utc": 1, "status": 1,
            "platform_telephony": 1, "answered_at_utc": 1, "call_response": 1, "_id": 0,
        },
    ):
        if doc.get("platform_telephony"):
            total += _answered_seconds(doc, now)
            continue
        duration = doc.get("duration")
        if isinstance(duration, (int, float)) and duration > 0:
            total += float(duration)
        elif _is_open(doc, now):
            started = _parse(doc.get("start_time_utc"))
            if started:
                total += max(0.0, (now - started).total_seconds())
    return total


def _answered_seconds(doc: dict[str, Any], now: datetime) -> float:
    """A shared-number call is billed from when the callee picked up (the
    carrier bills from answer): a call that only rang, or that voicemail
    picked up, costs nothing."""
    if doc.get("call_response") == "voicemail":
        return 0.0
    answered = _parse(doc.get("answered_at_utc"))
    if answered is None:
        # No answer stamp (its update failed): fall back to the whole call if
        # the runtime reported it answered.
        duration = doc.get("duration")
        if doc.get("call_response") == "answered" and isinstance(duration, (int, float)):
            return max(0.0, float(duration))
        return 0.0
    ended = _parse(doc.get("end_time_utc"))
    if ended is None:
        if not _is_open(doc, now):
            return 0.0
        ended = now
    return max(0.0, (ended - answered).total_seconds())


def browser_seconds_today(org_id: str, now: datetime | None = None) -> float:
    """Browser (web) call seconds today."""
    return _seconds_today(org_id, {"$eq": "web"}, now)


def phone_seconds_today(org_id: str, now: datetime | None = None) -> float:
    """Telephony call seconds today (every call type except browser calls)."""
    return _seconds_today(org_id, {"$ne": "web"}, now)


def concurrency_limit() -> int:
    """Simultaneous calls per organisation: the sandbox's while its limits are on."""
    return int(settings.SANDBOX_CONCURRENT_CALLS if enabled() else settings.DEFAULT_ORG_CONCURRENCY_LIMIT)


def active_calls(org_id: str, now: datetime | None = None) -> int:
    now = now or _now()
    since = (now - STALE_CALL).isoformat()
    return sum(
        1
        for doc in get_database()[CALLS].find(
            {**_org_calls(org_id), "start_time_utc": {"$gte": since}, "end_time_utc": None},
            {"status": 1, "start_time_utc": 1, "end_time_utc": 1, "_id": 0},
        )
        if _is_open(doc, now)
    )


def _exempt(org_id: str) -> bool:
    from app.services.try_agent import PREVIEW_ORG_ID

    # The public preview has its own caps (TRY_* settings) and bills nobody.
    return org_id == PREVIEW_ORG_ID


def check_daily_minutes(org_id: str, *, phone: bool = False) -> None:
    """Refuse when the organisation used today's browser minutes (a browser
    call) or today's phone minutes (a phone call). The two are separate."""
    if not enabled() or not org_id or _exempt(org_id):
        return
    if not phone:
        minutes = settings.SANDBOX_TEST_MINUTES_PER_DAY
        if minutes > 0 and browser_seconds_today(org_id) >= minutes * 60:
            raise SandboxLimitError(
                f"Your organisation has used today's {minutes} browser test minutes. They reset at midnight India time.",
                status_code=429,
                code="test_minutes",
            )
        return
    phone_minutes = settings.SANDBOX_PHONE_MINUTES_PER_DAY
    if phone_minutes > 0 and phone_seconds_today(org_id) >= phone_minutes * 60:
        raise SandboxLimitError(
            f"Your organisation has used today's {phone_minutes} phone minutes. They reset at midnight India time.",
            status_code=429,
            code="phone_minutes",
        )


def check_call_start(org_id: str, *, concurrency: bool = True, phone: bool = False) -> None:
    """Refuse a new call when the organisation used today's minutes for its
    kind (browser or ``phone``) or has the maximum number of calls
    running. Campaigns pass ``concurrency=False``: their dispatcher already
    holds a concurrency slot for the call."""
    if not enabled() or not org_id or _exempt(org_id):
        return
    check_daily_minutes(org_id, phone=phone)
    most = concurrency_limit()
    if concurrency and most > 0 and active_calls(org_id) >= most:
        raise SandboxLimitError(
            f"{most} calls are already running in your organisation, the most at once. Try again when one ends.",
            status_code=429,
            code="concurrency",
        )


# --- call length -----------------------------------------------------------------------


def max_call_seconds() -> int | None:
    """The longest a sandbox call may run, or None when there's no cap."""
    if not enabled() or settings.SANDBOX_MAX_CALL_SECONDS <= 0:
        return None
    return int(settings.SANDBOX_MAX_CALL_SECONDS)


def clamp_call_seconds(agent: dict[str, Any]) -> dict[str, Any]:
    """The agent as the voice runtime should run it: ``call_timeout_seconds``
    no longer than the sandbox cap (the runtime ends the call there)."""
    cap = max_call_seconds()
    if cap is None or not isinstance(agent, dict):
        return agent
    config = dict(agent.get("config") or {})
    behaviour = dict(config.get("behaviour") or {})
    current = behaviour.get("call_timeout_seconds")
    if not isinstance(current, (int, float)) or current <= 0 or current > cap:
        behaviour["call_timeout_seconds"] = cap
    # Tells the runtime to end the call there (it doesn't for unmarked agents).
    behaviour["enforce_call_timeout"] = True
    config["behaviour"] = behaviour
    return {**agent, "config": config}


# --- campaigns ---------------------------------------------------------------------------

CAMPAIGNS = "Campaigns"
# A campaign holds the organisation's one campaign while it runs, syncs, or
# waits out the day after the sandbox paused it (a campaign the user paused doesn't).
_ACTIVE_STATES = ("running", "syncing")
LIMIT_PAUSE_REASON = "sandbox_daily_limit"


def check_campaign_rows(name: str, count: int) -> None:
    most = settings.SANDBOX_CAMPAIGN_MAX_ROWS
    if enabled() and most > 0 and count > most:
        raise SandboxLimitError(
            f"{name} has {count} numbers. Sandbox campaigns can call up to {most}.", status_code=400, code="campaign_rows"
        )


def _active_campaign_query(org_id: str) -> dict[str, Any]:
    return {
        "org_id": org_id,
        "$or": [{"state": {"$in": list(_ACTIVE_STATES)}}, {"state": "paused", "paused_reason": LIMIT_PAUSE_REASON}],
    }


def active_campaigns(org_id: str, exclude: str | None = None) -> int:
    query = _active_campaign_query(org_id)
    if exclude:
        query["campaign_id"] = {"$ne": exclude}
    return get_database()[CAMPAIGNS].count_documents(query)


def check_campaign_start(org_id: str, campaign_id: str) -> None:
    """Refuse starting (or resuming) a campaign while another one holds the slot."""
    most = settings.SANDBOX_ACTIVE_CAMPAIGNS
    if not enabled() or most <= 0 or not org_id:
        return
    if active_campaigns(org_id, exclude=campaign_id) >= most:
        raise SandboxLimitError(
            "One campaign can run at a time in the sandbox." if most == 1
            else f"{most} campaigns can run at a time in the sandbox.",
            status_code=409,
            code="active_campaigns",
        )


# --- knowledge base and contact lists ----------------------------------------------------


def check_kb_pdf(content: bytes) -> None:
    """Text-based English PDFs only (scanned or image-only pages have no text to answer from)."""
    if not enabled() or not settings.SANDBOX_KB_TEXT_PDF_ONLY:
        return
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(content))
        if reader.is_encrypted:
            raise SandboxLimitError("This PDF is password-protected. Upload a copy without a password.", status_code=400)
        text = " ".join((page.extract_text() or "") for page in reader.pages[:_PDF_PAGES_CHECKED])
    except SandboxLimitError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError, OSError) as exc:
        logger.info("Knowledge upload is not a readable PDF: %s", type(exc).__name__)
        raise SandboxLimitError("Couldn't read this PDF. Upload a text-based PDF.", status_code=400) from exc
    letters = [c for c in text if c.isalpha()]
    if len(letters) < _MIN_PDF_TEXT:
        raise SandboxLimitError(
            "This PDF has no readable text (scanned pages or images). Upload a text-based PDF.", status_code=400
        )
    latin = sum(1 for c in letters if c.isascii())
    if latin / len(letters) < _MIN_ENGLISH_SHARE:
        raise SandboxLimitError("The sandbox knowledge base takes English PDFs only for now.", status_code=400)


def contact_list_max_bytes() -> int:
    return int(settings.CAMPAIGN_MAX_CSV_BYTES)


# --- what the limits page shows ------------------------------------------------------------


def _mb(value: int) -> int:
    return int(value // (1024 * 1024))


def _lent_providers() -> list[str]:
    """Provider ids the platform lends every workspace (DEFAULT_PROVIDERS with a
    key in place). Ids only, never keys."""
    from app.services import auth_service

    try:
        return sorted(auth_service.lent_providers())
    except Exception:
        logger.warning("Couldn't list the platform's lent providers", exc_info=True)
        return []


def summary(org_id: str, ip: str | None) -> dict[str, Any]:
    """Every limit, with this organisation's (and this network's) use where it has one."""
    now = _now()
    start = day_start(now)
    resets_at = (start + timedelta(days=1)).isoformat()
    used_seconds = browser_seconds_today(org_id, now) if org_id else 0.0
    phone_seconds = phone_seconds_today(org_id, now) if org_id else 0.0
    agents = get_database()["Agents"].count_documents({"org_id": org_id, "archived": {"$ne": True}}) if org_id else 0
    running = active_campaigns(org_id) if org_id else 0
    return {
        "enabled": enabled(),
        "organisations": {"limit": settings.SANDBOX_ORGS_PER_IP, "used": orgs_from_ip(ip)},
        "agents": {"limit": None, "used": agents},
        "test_minutes": {
            "limit": settings.SANDBOX_TEST_MINUTES_PER_DAY,
            "used": round(used_seconds / 60, 1),
            "resets_at": resets_at,
        },
        "phone_minutes": {
            "limit": settings.SANDBOX_PHONE_MINUTES_PER_DAY,
            "used": round(phone_seconds / 60, 1),
            "resets_at": resets_at,
        },
        "concurrency": {"limit": concurrency_limit(), "used": active_calls(org_id, now) if org_id else 0},
        "campaigns": {
            "running": running,
            "limit": settings.SANDBOX_ACTIVE_CAMPAIGNS,
            "max_numbers": settings.SANDBOX_CAMPAIGN_MAX_ROWS,
        },
        "call_max_seconds": settings.SANDBOX_MAX_CALL_SECONDS,
        "languages": LANGUAGES_LABEL,
        "knowledge_base": {"documents": None, "max_mb": _mb(settings.KB_MAX_UPLOAD_BYTES), "format": "PDF", "language": "English"},
        "contact_lists": {"max_mb": _mb(contact_list_max_bytes()), "formats": [".csv", ".xlsx"]},
        # So Integrations can list what comes with the sandbox (e.g. OpenAI and Gemma).
        "lent_providers": _lent_providers(),
    }
