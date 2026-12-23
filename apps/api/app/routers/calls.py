"""Outbound and inbound call routes."""

from __future__ import annotations

import logging
import posixpath
import re
import threading
import time
from dataclasses import dataclass
from functools import partial
from pathlib import PurePosixPath
from typing import Any, Iterator, Literal, NoReturn
from urllib.parse import unquote

import redis
from botocore.exceptions import ClientError
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse

from app.auth import get_current_user, verify_api_key
from app.config import settings
from app.services.eventlog import Actor, Resource, Target, emit
from app.services.eventlog.registry import (
    CALL_PROVIDER_RECORDING_DOWNLOADED,
    CALL_PROVIDER_RECORDING_VIEWED,
    CALL_RECORDING_DOWNLOADED,
    CALL_RECORDING_VIEWED,
    CALL_TRANSCRIPT_DOWNLOADED,
    CALL_TRANSCRIPT_VIEWED,
    EventType,
)
from app.models.schemas import (
    CallAnalyticsResponse,
    CallLogListResponse,
    CallLogResponse,
    CallLogUpdateRequest,
    CallMetricsBody,
    CallMetricsResponse,
    CallTranslateResponse,
    InboundCallRegisterRequest,
    InboundCallRegisterResponse,
    OutboundCallRegisterRequest,
    OutboundCallRegisterResponse,
    OutboundCallRequest,
    OutboundCallResponse,
    WebCallRegisterRequest,
    WebCallRegisterResponse,
)
from app import rbac
from app.services import agent_service, call_analysis, member_service, org_service, shared_telephony
from app.services.call_log_service import (
    CallLogListFilters,
    CallLogNotFoundError,
    count_call_logs,
    find_call_log_by_provider_sid,
    get_call_log,
    get_visible_call_log,
    get_org_call_analytics,
    list_call_logs_by_org,
    patch_call_log,
    patch_call_log_by_provider_sid,
    transform_call_log_urls,
)
from app.services.call_metrics_service import (
    CallMetricsNotFoundError,
    get_call_metrics,
    upsert_call_metrics,
)
from app.services.inbound_call_service import InboundCallError, register_inbound_call
from app.services.outbound_call_service import (
    OutboundCallError,
    initiate_outbound_call,
    register_outbound_call,
)
from app.services.translation_service import (
    LANGUAGE_TAG_PATTERN,
    MAX_OUTPUT_TOKENS,
    MAX_TRANSCRIPT_CHARS,
    PROMPT_VERSION,
    TranslationError,
    TranslationErrorReason,
    normalize_target_lang,
    translate_transcript,
)
from app.services.web_call_service import WebCallError, register_web_call
from app.services.secure.contact_ingest import protect_number
from app.services.secure.keys import VaultKeyError
from app.services.secure.masking import mask_call_logs, mask_one
from app.storage.object_storage import (
    STORAGE_ERRORS,
    ObjectStorage,
    StoredObject,
    describe_storage_error,
    error_code,
    is_not_found,
)

router = APIRouter(prefix="/calls", tags=["calls"])
logger = logging.getLogger(__name__)


def _require_active_org(current_user: dict[str, Any]) -> str:
    org_id = current_user.get("org_id")
    if not org_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No active organisation in token",
        )
    return str(org_id)


def _raise_outbound_error(exc: OutboundCallError) -> None:
    raise HTTPException(
        status_code=exc.status_code,
        detail=exc.message,
    ) from exc


def _raise_shared_refusal(exc: shared_telephony.SandboxCallRefused) -> None:
    """Shared-number refusals are 409 with ``{code, message}`` for the UI."""
    raise HTTPException(status_code=exc.status_code, detail=exc.detail()) from exc


async def _release_if_ended(patch: dict[str, Any], doc: dict[str, Any]) -> None:
    """A shared-number call gives back its lines and phone lock when it ends.
    Idempotent, so the runtime's finalize and the hangup webhook can both call it."""
    if patch.get("end_time_utc") and (doc or {}).get("call_id"):
        await shared_telephony.release_call(str(doc["call_id"]))


def _raise_inbound_error(exc: InboundCallError) -> None:
    raise HTTPException(
        status_code=exc.status_code,
        detail=exc.message,
    ) from exc


def _raise_web_call_error(exc: WebCallError) -> None:
    raise HTTPException(
        status_code=exc.status_code,
        detail=exc.message,
    ) from exc


def _call_related(org_id: str, call: dict[str, Any]) -> list[Resource]:
    """The call's agent and campaign, for its audit events.

    The agent is named as it is now, or as it was on the call if since deleted.
    The call lookup already resolved the campaign name.
    """
    related: list[Resource] = []
    agent_id = call.get("agent_id")
    if agent_id:
        name = agent_service.agent_name_for_audit(org_id, agent_id, call.get("agent_name"))
        related.append(Resource("agent", str(agent_id), name))
    campaign_id = call.get("campaign_id")
    if campaign_id:
        related.append(Resource("campaign", str(campaign_id), call.get("campaign_name")))
    return related


def _raise_call_not_found(exc: CallLogNotFoundError) -> NoReturn:
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=str(exc),
    ) from exc


def _raise_call_metrics_not_found(exc: CallMetricsNotFoundError) -> None:
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=str(exc),
    ) from exc


# Known artifact formats: object suffix -> (content type, download extension).
# A ``None`` content type keeps the artifact's default.
_ARTIFACT_FORMATS: dict[str, tuple[str | None, str]] = {
    ".wav": ("audio/wav", "wav"),
    ".mp3": ("audio/mpeg", "mp3"),
    ".txt": ("text/plain; charset=utf-8", "txt"),
    ".json": (None, "json"),
}


def _artifact_format(object_name: str) -> tuple[str | None, str]:
    return _ARTIFACT_FORMATS.get(PurePosixPath(object_name).suffix.lower(), (None, "bin"))


def _artifact_content_type(object_name: str, default: str) -> str:
    return _artifact_format(object_name)[0] or default


def _raise_404_on_missing_key(exc: ClientError, object_name: str) -> NoReturn:
    if is_not_found(exc):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"File not found: {object_name}",
        ) from exc
    # Any other S3 error code (AccessDenied, InvalidAccessKeyId, SlowDown,
    # ...) is a storage-backend failure, not a client mistake — surface it
    # as a clean 503 instead of letting a bare ClientError escape as an
    # unhandled 500.
    logger.error("Storage error reading %s: %s", object_name, describe_storage_error(exc))
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=f"Storage error while accessing {object_name}: {error_code(exc)}",
    ) from exc


def _get_object_or_404(storage: ObjectStorage, bucket_name: str, object_name: str) -> StoredObject:
    """Fetch an object, turning a delete-after-exists-check race into the
    same 404 the existence check itself would have raised."""
    try:
        return storage.open_object(bucket_name, object_name)
    except ClientError as exc:
        _raise_404_on_missing_key(exc, object_name)


def _stream_object(
    bucket_name: str,
    object_name: str,
    content_type: str,
    *,
    storage: ObjectStorage | None = None,
    headers: dict[str, str] | None = None,
) -> StreamingResponse:
    storage = storage or ObjectStorage()

    def iterator() -> Iterator[bytes]:
        obj = storage.open_object(bucket_name, object_name)
        try:
            yield from obj.iter_chunks(32 * 1024)
        finally:
            obj.close()

    return StreamingResponse(iterator(), media_type=content_type, headers=headers)


@router.post(
    "/outbound",
    response_model=OutboundCallResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_outbound_call(
    body: OutboundCallRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Initiate an outbound call and register a CallLog with status initiated.

    VoicEra Secure: the destination is hashed and encrypted under the
    adopter's own keys and the CallLog keeps only its contact ID and masked
    form. The plain number is used for the dial and not stored.
    """
    org_id = _require_active_org(current_user)
    contact_id = None
    try:
        contact_id = protect_number(
            org_id, body.to_number, actor_email=str(current_user.get("email") or ""), source={"outbound_api": True}
        )
    except VaultKeyError as exc:
        # Nothing raw is stored either way; the call proceeds without a vault link.
        logger.warning("Outbound number not vaulted (vault unavailable): %s", exc)
    try:
        return await initiate_outbound_call(
            org_id,
            body.agent_id,
            body.to_number,
            from_number=body.from_number,
            custom_variables=body.custom_variables,
            contact_id=contact_id,
        )
    except shared_telephony.SandboxCallRefused as exc:
        _raise_shared_refusal(exc)
    except OutboundCallError as exc:
        _raise_outbound_error(exc)


@router.post(
    "/outbound/register",
    response_model=OutboundCallRegisterResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register_outbound_call_log(
    body: OutboundCallRegisterRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Register an outbound CallLog when the voice runtime stream starts (no dial)."""
    org_id = _require_active_org(current_user)
    try:
        return register_outbound_call(
            org_id,
            body.agent_id,
            provider_call_sid=body.provider_call_sid,
            from_number=body.from_number,
            to_number=body.to_number,
        )
    except OutboundCallError as exc:
        _raise_outbound_error(exc)


@router.post(
    "/inbound",
    response_model=InboundCallRegisterResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_inbound_call(
    body: InboundCallRegisterRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Register an inbound call when the voice runtime answer webhook fires."""
    org_id = _require_active_org(current_user)
    try:
        return register_inbound_call(
            org_id,
            body.agent_id,
            provider_call_sid=body.provider_call_sid,
            from_number=body.from_number,
            to_number=body.to_number,
        )
    except InboundCallError as exc:
        _raise_inbound_error(exc)


@router.post(
    "/web",
    response_model=WebCallRegisterResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_web_call(
    body: WebCallRegisterRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Register a browser websocket session for CallLog artifacts."""
    org_id = _require_active_org(current_user)
    try:
        return register_web_call(
            org_id,
            body.agent_id,
            custom_variables=body.custom_variables,
        )
    except WebCallError as exc:
        _raise_web_call_error(exc)


@router.get("/by-provider-sid/{provider_call_sid}", response_model=CallLogResponse)
async def get_call_by_provider_sid(
    provider_call_sid: str,
    _: bool = Depends(verify_api_key),
) -> dict[str, Any]:
    """Resolve a CallLog by provider SID (voice server; X-API-Key)."""
    sid = unquote(provider_call_sid).strip()
    doc = find_call_log_by_provider_sid(sid)
    if not doc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Call log not found for provider sid: {sid}",
        )
    return transform_call_log_urls(doc, api_prefix=settings.API_V1_PREFIX)


@router.patch("/by-provider-sid/{provider_call_sid}", response_model=CallLogResponse)
async def patch_call_by_provider_sid(
    provider_call_sid: str,
    body: CallLogUpdateRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Patch a CallLog by telephony provider SID (runtime hangup callbacks)."""
    org_id = _require_active_org(current_user)
    patch = body.model_dump(exclude_unset=True)
    if not patch:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No fields to update",
        )
    try:
        doc = patch_call_log_by_provider_sid(org_id, provider_call_sid, patch)
    except CallLogNotFoundError as exc:
        _raise_call_not_found(exc)
    await _release_if_ended(patch, doc)
    return mask_one(transform_call_log_urls(doc, api_prefix=settings.API_V1_PREFIX), org_id=org_id)


@router.patch("/{call_id}", response_model=CallLogResponse)
async def patch_call(
    call_id: str,
    body: CallLogUpdateRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Patch artifact URLs on a CallLog (bot JWT supported)."""
    org_id = _require_active_org(current_user)
    patch = body.model_dump(exclude_unset=True)
    if not patch:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No fields to update",
        )
    try:
        doc = patch_call_log(org_id, call_id, patch)
    except CallLogNotFoundError as exc:
        _raise_call_not_found(exc)
    await _release_if_ended(patch, doc)
    if "transcript_url" in patch or "call_response" in patch:
        await call_analysis.after_call_update(org_id, doc)
    return mask_one(transform_call_log_urls(doc, api_prefix=settings.API_V1_PREFIX), org_id=org_id)


ArtifactMode = Literal["view", "download"]


@dataclass(frozen=True)
class _Artifact:
    url_field: str
    file_stem: str
    file_label: str
    missing_detail: str
    invalid_detail: str
    default_content_type: str


ARTIFACTS: dict[str, _Artifact] = {
    "recording": _Artifact(
        url_field="recording_url",
        file_stem="recording",
        file_label="Recording",
        missing_detail="Recording not found for this call",
        invalid_detail="Invalid recording URL on call log",
        default_content_type="audio/wav",
    ),
    "provider_recording": _Artifact(
        url_field="provider_recording_url",
        file_stem="provider-recording",
        file_label="Recording",
        missing_detail="Provider recording not found for this call",
        invalid_detail="Invalid provider recording URL on call log",
        default_content_type="audio/wav",
    ),
    "transcript": _Artifact(
        url_field="transcript_url",
        file_stem="transcript",
        file_label="Transcript",
        missing_detail="Transcript not found for this call",
        invalid_detail="Invalid transcript URL on call log",
        default_content_type="text/plain; charset=utf-8",
    ),
}

ARTIFACT_EVENTS: dict[tuple[str, ArtifactMode], EventType] = {
    ("recording", "view"): CALL_RECORDING_VIEWED,
    ("recording", "download"): CALL_RECORDING_DOWNLOADED,
    ("provider_recording", "view"): CALL_PROVIDER_RECORDING_VIEWED,
    ("provider_recording", "download"): CALL_PROVIDER_RECORDING_DOWNLOADED,
    ("transcript", "view"): CALL_TRANSCRIPT_VIEWED,
    ("transcript", "download"): CALL_TRANSCRIPT_DOWNLOADED,
}

_UNSAFE_FILENAME_CHARS = re.compile(r"[^A-Za-z0-9_-]")


class _ArtifactError(Exception):
    def __init__(self, reason: str, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.status_code = status_code
        self.detail = detail

    def http(self) -> HTTPException:
        return HTTPException(status_code=self.status_code, detail=self.detail)


def _resolve_artifact(
    storage: ObjectStorage, call: dict[str, Any], artifact: _Artifact
) -> tuple[str, str]:
    artifact_url = call.get(artifact.url_field)
    if not artifact_url:
        raise _ArtifactError(
            "artifact_missing", status.HTTP_404_NOT_FOUND, artifact.missing_detail
        )

    parsed = ObjectStorage.parse_object_url(str(artifact_url))
    if not parsed:
        raise _ArtifactError(
            "invalid_artifact_url", status.HTTP_400_BAD_REQUEST, artifact.invalid_detail
        )

    bucket_name, object_name = parsed
    try:
        exists = storage.object_exists(bucket_name, object_name)
    except STORAGE_ERRORS as exc:
        logger.error(
            "Artifact storage check failed for %s/%s: %s",
            bucket_name,
            object_name,
            describe_storage_error(exc),
        )
        raise _ArtifactError(
            "storage_unavailable",
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Call artifact storage is unavailable. Try again shortly.",
        ) from exc
    if not exists:
        raise _ArtifactError(
            "artifact_missing",
            status.HTTP_404_NOT_FOUND,
            f"{artifact.file_label} file not found: {object_name}",
        )
    return bucket_name, object_name


def _download_disposition(call: dict[str, Any], artifact: _Artifact, object_name: str) -> str:
    """Attachment filename from the stored call ID and an allow-listed extension."""
    call_id = _UNSAFE_FILENAME_CHARS.sub("", str(call.get("call_id") or "")) or "call"
    extension = _artifact_format(object_name)[1]
    return f'attachment; filename="{call_id}-{artifact.file_stem}.{extension}"'


def _serve_artifact(
    current_user: dict[str, Any],
    call_id: str,
    artifact_name: str,
    mode: ArtifactMode,
) -> StreamingResponse:
    """Authorise, record the access, then stream one call artifact from object storage."""
    org_id = _require_active_org(current_user)
    artifact = ARTIFACTS[artifact_name]
    record = partial(
        emit,
        ARTIFACT_EVENTS[(artifact_name, mode)],
        org_id=org_id,
        actor=Actor.from_user(current_user),
        target=Target("call", call_id),
    )
    try:
        call = get_visible_call_log(org_id, call_id)
    except CallLogNotFoundError as exc:
        record(outcome="failure", data={"reason": "call_not_found"})
        _raise_call_not_found(exc)

    record = partial(record, related=_call_related(org_id, call))
    try:
        storage = ObjectStorage()
        bucket_name, object_name = _resolve_artifact(storage, call, artifact)
    except _ArtifactError as exc:
        record(outcome="failure", data={"reason": exc.reason})
        raise exc.http() from exc

    # Recorded before the first byte, so a client disconnect cannot skip it.
    record(data={"object_key": object_name})
    headers = (
        {"Content-Disposition": _download_disposition(call, artifact, object_name)}
        if mode == "download"
        else None
    )
    content_type = _artifact_content_type(object_name, artifact.default_content_type)
    return _stream_object(
        bucket_name, object_name, content_type, storage=storage, headers=headers
    )


@router.get("/{call_id}/recording")
def get_call_recording(
    call_id: str,
    mode: ArtifactMode = Query("view"),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> StreamingResponse:
    """Stream the system (Pipecat) call recording from object storage."""
    return _serve_artifact(current_user, call_id, "recording", mode)


@router.get("/{call_id}/provider-recording")
def get_call_provider_recording(
    call_id: str,
    mode: ArtifactMode = Query("view"),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> StreamingResponse:
    """Stream the carrier / provider recording from object storage."""
    return _serve_artifact(current_user, call_id, "provider_recording", mode)


@router.get("/{call_id}/transcript")
def get_call_transcript(
    call_id: str,
    mode: ArtifactMode = Query("view"),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> StreamingResponse:
    """Stream the call transcript from object storage.

    Mock-provider calls keep a synthetic transcript inline on the call log
    (labelled as such); those are served from there instead."""
    org_id = _require_active_org(current_user)
    try:
        call: dict[str, Any] | None = get_visible_call_log(org_id, call_id)
    except CallLogNotFoundError:
        call = None  # _serve_artifact records and raises the not-found
    if call and call.get("transcript_inline"):
        label = (
            "SYNTHETIC TEST TRANSCRIPT (mock provider, not a real call)\n\n"
            if call.get("transcript_source") == "synthetic_mock"
            else ""
        )
        text = label + "\n".join(
            f"{t.get('role', '').upper()}: {t.get('text', '')}" for t in call["transcript_inline"]
        )
        headers = (
            {"Content-Disposition": f'attachment; filename="{call_id}-transcript.txt"'}
            if mode == "download"
            else None
        )
        return StreamingResponse(
            iter([text.encode("utf-8")]), media_type="text/plain; charset=utf-8", headers=headers
        )
    return _serve_artifact(current_user, call_id, "transcript", mode)


def _resolve_transcript_object(org_id: str, call_id: str) -> tuple[str, str]:
    """Fetches the call log and validates/parses its transcript_url into a
    (bucket, object_name) pair, raising the same HTTP errors regardless of
    which route (stream vs. translate) is calling this."""
    try:
        call = get_visible_call_log(org_id, call_id)
    except CallLogNotFoundError as exc:
        _raise_call_not_found(exc)

    transcript_url = call.get("transcript_url")
    if not transcript_url:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transcript not found for this call",
        )

    parsed = ObjectStorage.parse_object_url(str(transcript_url))
    if not parsed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid transcript URL on call log",
        )

    bucket_name, object_name = parsed
    return bucket_name, object_name


_TRANSLATION_ERROR_STATUS: dict[TranslationErrorReason, int] = {
    TranslationErrorReason.INVALID_INPUT: status.HTTP_400_BAD_REQUEST,
    TranslationErrorReason.OVERSIZED: status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
    TranslationErrorReason.NOT_CONFIGURED: status.HTTP_409_CONFLICT,
    TranslationErrorReason.UPSTREAM: status.HTTP_502_BAD_GATEWAY,
}


def _raise_translation_error(exc: TranslationError) -> NoReturn:
    # .get(..., 502) rather than a bare lookup: a future TranslationErrorReason
    # added without a matching row here must still degrade to the old
    # catch-all upstream/502 behavior, not leak an unhandled KeyError as a 500.
    raise HTTPException(
        status_code=_TRANSLATION_ERROR_STATUS.get(exc.reason, status.HTTP_502_BAD_GATEWAY),
        detail=exc.message,
    ) from exc


# Bounds how many translations run at once PER PROCESS. This route is sync
# (see docstring below) and blocks a threadpool thread for up to
# REQUEST_TIMEOUT_SECONDS (one_shot_llm.py) per call — FastAPI's default
# threadpool (40 threads) is shared by every sync route in the app, so
# without a cap here a burst of translate requests can starve unrelated sync
# endpoints for up to a minute each. threading.Semaphore, not asyncio's: this
# code runs in a plain worker thread, not the event loop.
# NOT a cluster-wide limit: today's deploy runs a single uvicorn process
# (no --workers, no replicas — see Dockerfile/docker-compose.yaml), so this
# cap is the real cap. If this API is ever scaled to N processes/replicas,
# each gets its own independent semaphore and the true concurrency becomes
# 5*N with no cross-process coordination — replace this with a shared
# limiter (e.g. the Redis-backed one in app.services.call_concurrency) if
# that happens.
_TRANSLATE_CONCURRENCY_LIMIT = 5
# How long a 6th+ concurrent request waits for one of the 5 slots to free
# before giving up with a 503. Each held slot can run up to
# REQUEST_TIMEOUT_SECONDS (60s, one_shot_llm.py) — 30s gives a queued
# request a real chance to get a slot as others finish, rather than mostly
# failing fast the moment >5 people translate at once.
_TRANSLATE_ACQUIRE_TIMEOUT_SECONDS = 30.0
_translate_semaphore = threading.Semaphore(_TRANSLATE_CONCURRENCY_LIMIT)


# Worst-case UTF-8 size of a translation the service can produce; anything
# larger in the cache wasn't written by this route and isn't read.
_MAX_CACHED_TRANSLATION_BYTES = MAX_OUTPUT_TOKENS * 4

_redis_client: redis.Redis | None = None


def _get_redis() -> redis.Redis:
    global _redis_client
    if _redis_client is None:
        _redis_client = redis.Redis.from_url(settings.REDIS_URL, socket_timeout=2)
    return _redis_client


def _enforce_translate_rate_limit(org_id: str) -> None:
    """Per-org fixed one-minute window on uncached translations — each one is
    a paid completion on the org's own LLM key, and any member could otherwise
    loop over valid language tags to run up that bill. Fails closed: if Redis
    is unreachable the cost control can't be enforced, so refuse.
    ponytail: fixed window allows up to 2x the limit in a burst straddling a
    minute boundary; switch to a sliding window (sorted set) if the cap must
    hold strictly."""
    now = int(time.time())
    key = f"translate_rate:{org_id}:{now // 60}"
    try:
        pipe = _get_redis().pipeline()
        pipe.incr(key)
        pipe.expire(key, 120)
        count, _ = pipe.execute()
    except redis.RedisError as exc:
        logger.error("Translate rate limiter unavailable: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Translation is temporarily unavailable. Please try again shortly.",
        ) from exc
    if int(count) > settings.TRANSLATE_RATE_LIMIT_PER_MIN:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many translations for this organisation. Please wait a minute.",
            headers={"Retry-After": str(60 - now % 60)},
        )


# Short TTL, renewed while the request works (_keep_lock_alive): the lock
# lives exactly as long as the work, however slow the provider fallback chain
# is, and a crashed worker frees it within _LOCK_TTL_SECONDS.
_LOCK_TTL_SECONDS = 60
_LOCK_RENEW_SECONDS = 20


def _acquire_translate_lock(org_id: str, call_id: str, lang: str):
    """redis-py's Lock: token-safe release and renewal. Fails closed like the
    rate limiter: without Redis, duplicate paid calls can't be prevented.
    Conflict is 423, not 409 — 409 already means "no LLM provider configured",
    and the frontend retries only the in-progress case."""
    lock = _get_redis().lock(
        f"translate_lock:{org_id}:{call_id}:{lang}", timeout=_LOCK_TTL_SECONDS, blocking=False
    )
    try:
        acquired = lock.acquire()
    except redis.RedisError as exc:
        logger.error("Translate lock unavailable: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Translation is temporarily unavailable. Please try again shortly.",
        ) from exc
    if not acquired:
        raise HTTPException(
            status_code=status.HTTP_423_LOCKED,
            detail="This transcript is already being translated. Please wait a moment.",
        )
    return lock


def _keep_lock_alive(lock, stop: threading.Event) -> None:
    while not stop.wait(_LOCK_RENEW_SECONDS):
        try:
            lock.reacquire()  # resets TTL to _LOCK_TTL_SECONDS; token-checked
        except redis.RedisError as exc:  # incl. LockNotOwnedError
            logger.warning("Translate lock renewal failed: %s", type(exc).__name__)
            return


def _release_translate_lock(lock) -> None:
    try:
        lock.release()
    except redis.exceptions.LockError:
        # Renewal stopped (Redis blip) and the TTL ran out mid-work — a
        # duplicate request may have paid for a second completion.
        logger.warning("Translate lock expired before release")
    except redis.RedisError:
        pass  # Redis blip on release — the TTL cleans up


def _read_cached_translation(storage: ObjectStorage, bucket_name: str, key: str) -> str | None:
    """Best-effort cache read: any failure (miss, storage/network error,
    oversized or undecodable object) is a miss, never a failed request."""
    try:
        cached = storage.open_object(bucket_name, key)
    except Exception as exc:  # noqa: BLE001 — NoSuchKey, connection errors, etc.
        if not is_not_found(exc):
            logger.warning(
                "Failed to read cached translation %s: %s", key, describe_storage_error(exc)
            )
        return None
    try:
        length = cached.content_length
        if length is not None and int(length) > _MAX_CACHED_TRANSLATION_BYTES:
            logger.warning("Ignoring oversized cached translation %s", key)
            return None
        data = cached.read(_MAX_CACHED_TRANSLATION_BYTES + 1)
        if len(data) > _MAX_CACHED_TRANSLATION_BYTES:
            return None  # no/false Content-Length — never serve a truncated read
        return data.decode("utf-8")
    except Exception:  # noqa: BLE001
        return None
    finally:
        cached.close()


def _write_cached_translation(storage: ObjectStorage, bucket_name: str, key: str, text: str) -> None:
    """Best-effort: the translation is already paid for, so a storage failure
    is logged (the storage error, never the content) and the result is still returned."""
    data = text.encode("utf-8")
    if len(data) > _MAX_CACHED_TRANSLATION_BYTES:
        # Would be rejected on read anyway — don't store what can't be served.
        logger.warning("Not caching oversized translation %s (%d bytes)", key, len(data))
        return
    try:
        storage.put_object(
            key, data, bucket_name=bucket_name, content_type="text/plain; charset=utf-8"
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to cache translation %s: %s", key, describe_storage_error(exc))


@router.post("/{call_id}/translate", response_model=CallTranslateResponse)
def translate_call_transcript(
    call_id: str,
    target_lang: str = Query(..., pattern=LANGUAGE_TAG_PATTERN),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> CallTranslateResponse:
    """LLM-backed translation of the whole persisted transcript in one
    request, so each line has the full conversation as context. The result is
    cached beside the transcript (same bucket and {org}/{call}/ prefix), keyed
    by target_lang and PROMPT_VERSION, so reopening a call doesn't pay for
    another completion. The cache is best-effort: storage errors fall through
    to the LLM (on read) or are logged (on write), never failing the request.
    Uncached translations are rate-limited per org (TRANSLATE_RATE_LIMIT_PER_MIN).

    Deliberately a SYNC route (not `async def`): it calls the sync OpenAI
    client and sync S3 client. FastAPI runs sync route handlers in a
    worker threadpool, so a slow translation blocks one worker thread, not
    the server's single event loop. Declaring this `async def` while calling
    blocking I/O inside it would freeze the entire process for the duration
    of the LLM call, blocking every other request on the server.
    """
    # Shape is also enforced by the Query pattern; this adds the supported-
    # language allowlist and runs before target_lang becomes part of an
    # object key or the service is reached.
    lang = normalize_target_lang(target_lang)
    if lang is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Unsupported target language.",
        )
    org_id = _require_active_org(current_user)
    bucket_name, object_name = _resolve_transcript_object(org_id, call_id)

    storage = ObjectStorage()
    # Derived transcript data: same bucket and {org}/{call}/ prefix as the
    # transcript, so the same isolation applies — and any future call
    # deletion must remove the whole prefix, not just transcript.txt.
    cache_key = posixpath.join(
        posixpath.dirname(object_name), f"translation.{lang}.{PROMPT_VERSION}.txt"
    )
    cached_text = _read_cached_translation(storage, bucket_name, cache_key)
    if cached_text is not None:
        return CallTranslateResponse(translated_text=cached_text, target_lang=target_lang)

    # One in-flight translation per (org, call, language): concurrent identical
    # requests used to each pay for a completion. A loser gets 423 at once —
    # no quota spent, no LLM call — and the frontend retries into the cache.
    lock = _acquire_translate_lock(org_id, call_id, lang)
    stop_renewal = threading.Event()
    keeper = threading.Thread(target=_keep_lock_alive, args=(lock, stop_renewal), daemon=True)
    keeper.start()
    try:
        # The previous holder may have finished between our miss and our lock.
        cached_text = _read_cached_translation(storage, bucket_name, cache_key)
        if cached_text is not None:
            return CallTranslateResponse(translated_text=cached_text, target_lang=target_lang)

        _enforce_translate_rate_limit(org_id)

        # The semaphore wraps the storage fetch too, not just the LLM call: the
        # limit exists to stop a burst of requests from starving unrelated sync
        # endpoints on FastAPI's shared threadpool (see comment above
        # _TRANSLATE_CONCURRENCY_LIMIT), and that starvation risk starts at the
        # first blocking I/O call, not just the LLM one.
        if not _translate_semaphore.acquire(timeout=_TRANSLATE_ACQUIRE_TIMEOUT_SECONDS):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Too many translations in progress. Please try again shortly.",
            )
        try:
            response = _get_object_or_404(storage, bucket_name, object_name)
            try:
                # Reject on the object's declared byte size before reading it into
                # worker memory — translate_transcript's MAX_TRANSCRIPT_CHARS check
                # only runs after a full read, so without this an oversized (or
                # malicious) object would still be read whole first. UTF-8
                # bytes-per-char is 1-4 depending on script, so this is a generous
                # over-estimate (assume worst case); translate_transcript's own
                # char-count check remains the precise limit. Reading content-length
                # off the GET response (rather than a separate HEAD call)
                # avoids a second storage round trip for the common case.
                content_length = response.content_length
                if content_length is not None and int(content_length) > MAX_TRANSCRIPT_CHARS * 4:
                    raise HTTPException(
                        status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                        detail=f"Transcript is too long to translate in one request ({content_length} bytes).",
                    )
                try:
                    raw_text = response.read().decode("utf-8")
                except UnicodeDecodeError as exc:
                    # Corrupt stored data, not a transient dependency failure —
                    # retrying never fixes this. 500 error
                    raise HTTPException(
                        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                        detail="Stored transcript is not valid UTF-8 text.",
                    ) from exc
            finally:
                response.close()

            try:
                translated_text = translate_transcript(raw_text, lang, org_id)
            except TranslationError as exc:
                _raise_translation_error(exc)
        finally:
            _translate_semaphore.release()

        _write_cached_translation(storage, bucket_name, cache_key, translated_text)
    finally:
        stop_renewal.set()
        keeper.join(timeout=5)  # never touch the lock from two threads at once
        _release_translate_lock(lock)
    return CallTranslateResponse(translated_text=translated_text, target_lang=target_lang)


@router.get("/{call_id}/metrics", response_model=CallMetricsResponse)
async def get_call_metrics_route(
    call_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Fetch pipeline metrics for one call (bot JWT supported)."""
    org_id = _require_active_org(current_user)
    try:
        return get_call_metrics(org_id, call_id)
    except CallLogNotFoundError as exc:
        _raise_call_not_found(exc)
    except CallMetricsNotFoundError as exc:
        _raise_call_metrics_not_found(exc)


@router.put("/{call_id}/metrics", response_model=CallMetricsResponse)
async def put_call_metrics(
    call_id: str,
    body: CallMetricsBody,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Upsert pipeline metrics for one call (bot JWT supported; write-once)."""
    org_id = _require_active_org(current_user)
    try:
        return upsert_call_metrics(org_id, call_id, body.model_dump())
    except CallLogNotFoundError as exc:
        _raise_call_not_found(exc)


@router.get("/org/{org_id}", response_model=CallLogListResponse)
async def list_org_calls(
    org_id: str,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    campaign_id: str | None = Query(default=None, description="Only this campaign's calls"),
    exclude_campaign: bool = Query(
        default=False,
        description="If true, return only one-off calls (no campaign_id)",
    ),
    agent_id: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    call_type: str | None = Query(default=None),
    call_response: str | None = Query(default=None),
    created_after: str | None = Query(
        default=None,
        description="ISO-8601 lower bound on created_at (inclusive)",
    ),
    created_before: str | None = Query(
        default=None,
        description="ISO-8601 upper bound on created_at (inclusive)",
    ),
    date_from: str | None = Query(default=None, description="First local day, YYYY-MM-DD"),
    date_to: str | None = Query(default=None, description="Last local day, YYYY-MM-DD (inclusive)"),
    tz: str = Query(default="Asia/Kolkata", description="Time zone the days are in"),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> CallLogListResponse:
    """List call logs for an organisation (Bearer; must be a member of that org).

    Optional filters: one campaign, and a range of local days (both dates, inclusive).
    """
    token_org_id = _require_active_org(current_user)
    if org_id != token_org_id:
        membership = member_service.get_membership(current_user["email"], org_id)
        if not membership:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not authorized to access calls for this organisation",
            )

    if not org_service.get_organisation(org_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organisation not found",
        )

    if exclude_campaign and campaign_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="exclude_campaign and campaign_id cannot be combined",
        )

    filters = CallLogListFilters(
        campaign_id=campaign_id,
        exclude_campaign=exclude_campaign,
        agent_id=agent_id,
        status=status_filter,
        call_type=call_type,
        call_response=call_response,
        created_after=created_after,
        created_before=created_before,
    )
    day_range: dict[str, Any] | None = None
    if date_from or date_to:
        from app.services import campaign_insights

        try:
            start, end = campaign_insights.parse_period(date_from or date_to or "", date_to or date_from or "")
            lo, hi = campaign_insights.utc_bounds(start, end, campaign_insights.zone(tz))
        except campaign_insights.InsightsError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        day_range = {"created_at": {"$gte": lo, "$lt": hi}}
    logs = list_call_logs_by_org(org_id, limit=limit, offset=offset, filters=filters, extra=day_range)
    total = count_call_logs(org_id, filters, extra=day_range)
    details = _can_read_details(current_user, org_id)
    return CallLogListResponse(
        calls=mask_call_logs(
            (
                call_analysis.visible_to(transform_call_log_urls(log, api_prefix=settings.API_V1_PREFIX), details)
                for log in logs
            ),
            org_id=org_id,
        ),
        limit=limit,
        offset=offset,
        total=total,
    )


@router.get("/org/{org_id}/analytics", response_model=CallAnalyticsResponse)
async def get_org_call_analytics_route(
    org_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> CallAnalyticsResponse:
    """All-time call analytics for an organisation (Bearer; must be a member of that org)."""
    token_org_id = _require_active_org(current_user)
    if org_id != token_org_id:
        membership = member_service.get_membership(current_user["email"], org_id)
        if not membership:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not authorized to access calls for this organisation",
            )

    if not org_service.get_organisation(org_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organisation not found",
        )

    return CallAnalyticsResponse(**get_org_call_analytics(org_id))


@router.get("/{call_id}", response_model=CallLogResponse)
async def get_call(
    call_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Fetch one call log by id (same organisation only; bot JWT supported)."""
    org_id = _require_active_org(current_user)
    try:
        doc = get_visible_call_log(org_id, call_id)
    except CallLogNotFoundError as exc:
        _raise_call_not_found(exc)
    doc = call_analysis.visible_to(doc, _can_read_details(current_user, org_id))
    return mask_one(transform_call_log_urls(doc, api_prefix=settings.API_V1_PREFIX), org_id=org_id)


@router.post("/{call_id}/analyze", response_model=CallLogResponse)
async def analyse_call(
    call_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Run (or re-run) the analysis of one call from its transcript."""
    org_id = _require_active_org(current_user)
    try:
        doc = get_call_log(org_id, call_id)
    except CallLogNotFoundError as exc:
        _raise_call_not_found(exc)
    if str(doc.get("call_response") or "") in ("", "pending"):
        raise HTTPException(status_code=409, detail="This call hasn't finished yet.")
    synthetic = str(doc.get("transcript_source") or "") == "synthetic_mock"
    if str(doc.get("call_response")) == "answered" and not synthetic and not doc.get("transcript_url"):
        raise HTTPException(status_code=404, detail="No transcript is available for this call yet.")
    await call_analysis.after_call_update(org_id, {**doc, "analysis": None}, synthetic=synthetic)
    doc = get_call_log(org_id, call_id)
    return mask_one(transform_call_log_urls(doc, api_prefix=settings.API_V1_PREFIX), org_id=org_id)


def _can_read_details(current_user: dict[str, Any], org_id: str) -> bool:
    email = str(current_user.get("email") or "")
    role = str(current_user.get("role") or "") if email == rbac.BOT_SERVICE_EMAIL else rbac.membership_role(email, org_id)
    return rbac.has_permission(role, "recordings:read")
