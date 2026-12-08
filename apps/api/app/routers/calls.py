"""Outbound and inbound call routes."""

from __future__ import annotations

import logging
from typing import Any, Iterator
from urllib.parse import unquote

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse

from app.auth import get_current_user, verify_api_key
from app.config import settings
from app.services.call_admission import (
    AdmittedCall,
    CallAdmissionError,
    admit_call,
    bind_admitted_call,
    release_admitted_call,
)
from app.services.call_concurrency import call_concurrency
from app.models.schemas import (
    CallAnalyticsResponse,
    CallLogListResponse,
    CallLogResponse,
    CallLogUpdateRequest,
    CallMetricsBody,
    CallMetricsResponse,
    InboundCallRegisterRequest,
    InboundCallRegisterResponse,
    OutboundCallRegisterRequest,
    OutboundCallRegisterResponse,
    OutboundCallRequest,
    OutboundCallResponse,
    WebCallRegisterRequest,
    WebCallRegisterResponse,
)
from app.services import member_service, org_service, sandbox_telephony
from app.services.call_log_service import (
    CallLogListFilters,
    CallLogNotFoundError,
    count_call_logs,
    find_call_log_by_provider_sid,
    get_call_log,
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
from app.services.sandbox_telephony import SandboxCallRefused
from app.services.outbound_call_service import (
    uses_platform_telephony,
    OutboundCallError,
    initiate_outbound_call,
    register_outbound_call,
)
from app.services.web_call_service import WebCallError, register_web_call

logger = logging.getLogger(__name__)
from app.storage.minio_client import MinIOStorage

router = APIRouter(prefix="/calls", tags=["calls"])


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


def _raise_sandbox_refusal(exc: SandboxCallRefused) -> None:
    """409 with a machine-readable code (NUMBER_NOT_ALLOWED, ALREADY_CALLING,
    DAILY_LIMIT, LINES_BUSY) for the sandbox frontend."""
    raise HTTPException(status_code=exc.status_code, detail=exc.detail()) from exc


def _raise_admission_error(exc: CallAdmissionError) -> None:
    raise HTTPException(
        status_code=exc.status_code,
        detail=exc.message,
        headers={"Retry-After": str(exc.retry_after)},
    ) from exc


async def _sync_call_slot(call_id: str, patch: dict[str, Any]) -> None:
    """Free the call's concurrency slot when the CallLog records the end, and
    confirm a pending web slot once the runtime reports the session live.

    Done here rather than only via the runtime's terminal notify so a slot is
    released on every path that ends a call (finalize, hangup by call_id or
    provider SID). Release is idempotent; a Redis error must not fail the patch.
    """
    if patch.get("end_time_utc"):
        # Sandbox platform calls hold their own lines and phone lock (BE-5).
        # Idempotent and never raises; a no-op for every other call.
        await sandbox_telephony.release_call(call_id)
    try:
        if patch.get("end_time_utc"):
            await call_concurrency.release_call_slot(call_id)
        elif patch.get("status") == "in_progress":
            await call_concurrency.confirm_call_slot(call_id)
    except Exception as exc:
        logger.error("call_slot.sync_failed call_id=%s error=%s", call_id, exc)


def _raise_call_not_found(exc: CallLogNotFoundError) -> None:
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=str(exc),
    ) from exc


def _raise_call_metrics_not_found(exc: CallMetricsNotFoundError) -> None:
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=str(exc),
    ) from exc


def _artifact_content_type(object_name: str, default: str) -> str:
    if object_name.endswith(".wav"):
        return "audio/wav"
    if object_name.endswith(".mp3"):
        return "audio/mpeg"
    if object_name.endswith(".txt"):
        return "text/plain; charset=utf-8"
    return default


def _stream_minio_object(bucket_name: str, object_name: str, content_type: str):
    storage = MinIOStorage()

    def iterator() -> Iterator[bytes]:
        response = storage.client.get_object(bucket_name, object_name)
        try:
            for chunk in response.stream(32 * 1024):
                yield chunk
        finally:
            response.close()
            response.release_conn()

    return StreamingResponse(iterator(), media_type=content_type)


@router.post(
    "/outbound",
    response_model=OutboundCallResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_outbound_call(
    body: OutboundCallRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Initiate an outbound call and register a CallLog with status initiated."""
    org_id = _require_active_org(current_user)
    if uses_platform_telephony(org_id, body.agent_id):
        # Sandbox platform calls are admitted by sandbox_telephony.admit
        # inside initiate_outbound_call (phone lines, phone time), not here.
        admitted = AdmittedCall(slot=None)
    else:
        try:
            admitted = await admit_call(
                org_id=org_id,
                call_kind="outbound",
                current_user_email=current_user.get("email"),
            )
        except CallAdmissionError as exc:
            _raise_admission_error(exc)

    try:
        result = await initiate_outbound_call(
            org_id,
            body.agent_id,
            body.to_number,
            from_number=body.from_number,
            custom_variables=body.custom_variables,
        )
    except SandboxCallRefused as exc:
        await release_admitted_call(admitted)
        _raise_sandbox_refusal(exc)
    except OutboundCallError as exc:
        await release_admitted_call(admitted)
        _raise_outbound_error(exc)
    except Exception:
        await release_admitted_call(admitted)
        raise

    call_id = result.get("call_id")
    if call_id:
        await bind_admitted_call(admitted, str(call_id))
    else:
        # Stream-time CallLog providers (e.g. VI) return no call_id at dial
        # time, so there is nothing to bind and no hangup would ever free the
        # slot — release it now, as the campaign dispatcher does.
        await release_admitted_call(admitted)
    return result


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
        # No per-IP concurrency here: the caller is the runtime relaying a
        # telephony provider webhook, not the actual telephony caller — there
        # is no request/IP with a meaningful client address (call_kind
        # "inbound" skips per-IP in admit_call regardless).
        admitted = await admit_call(
            org_id=org_id,
            call_kind="inbound",
            current_user_email=current_user.get("email"),
        )
    except CallAdmissionError as exc:
        _raise_admission_error(exc)

    try:
        result = register_inbound_call(
            org_id,
            body.agent_id,
            provider_call_sid=body.provider_call_sid,
            from_number=body.from_number,
            to_number=body.to_number,
        )
    except InboundCallError as exc:
        await release_admitted_call(admitted)
        _raise_inbound_error(exc)
    except Exception:
        await release_admitted_call(admitted)
        raise

    call_id = result.get("call_id")
    if call_id:
        await bind_admitted_call(admitted, str(call_id))
    return result


@router.post(
    "/web",
    response_model=WebCallRegisterResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_web_call(
    body: WebCallRegisterRequest,
    request: Request,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Register a browser websocket session for CallLog artifacts."""
    org_id = _require_active_org(current_user)
    try:
        # The only call_kind where per-IP concurrency applies — this is the
        # one path with a real client address (subject to Layer 2b's caveat:
        # the runtime's self-mint fallback can still join a call without
        # going through this admission check at all).
        admitted = await admit_call(
            org_id=org_id,
            call_kind="web",
            request=request,
            current_user_email=current_user.get("email"),
        )
    except CallAdmissionError as exc:
        _raise_admission_error(exc)

    try:
        result = register_web_call(
            org_id,
            body.agent_id,
            custom_variables=body.custom_variables,
        )
    except WebCallError as exc:
        await release_admitted_call(admitted)
        _raise_web_call_error(exc)
    except Exception:
        await release_admitted_call(admitted)
        raise

    call_id = result.get("call_id")
    if call_id:
        await bind_admitted_call(admitted, str(call_id))
    return result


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
    if doc.get("call_id"):
        await _sync_call_slot(str(doc["call_id"]), patch)
    return transform_call_log_urls(doc, api_prefix=settings.API_V1_PREFIX)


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
    await _sync_call_slot(call_id, patch)
    return transform_call_log_urls(doc, api_prefix=settings.API_V1_PREFIX)


def _stream_call_artifact(
    call: dict[str, Any],
    *,
    url_field: str,
    missing_detail: str,
    invalid_detail: str,
    default_content_type: str,
) -> StreamingResponse:
    artifact_url = call.get(url_field)
    if not artifact_url:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=missing_detail,
        )

    parsed = MinIOStorage.parse_minio_url(str(artifact_url))
    if not parsed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=invalid_detail,
        )

    bucket_name, object_name = parsed
    storage = MinIOStorage()
    if not storage.object_exists(bucket_name, object_name):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Recording file not found: {object_name}",
        )

    content_type = _artifact_content_type(object_name, default_content_type)
    return _stream_minio_object(bucket_name, object_name, content_type)


@router.get("/{call_id}/recording")
async def get_call_recording(
    call_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> StreamingResponse:
    """Stream the system (Pipecat) call recording from MinIO."""
    org_id = _require_active_org(current_user)
    try:
        call = get_call_log(org_id, call_id)
    except CallLogNotFoundError as exc:
        _raise_call_not_found(exc)

    return _stream_call_artifact(
        call,
        url_field="recording_url",
        missing_detail="Recording not found for this call",
        invalid_detail="Invalid recording URL on call log",
        default_content_type="audio/wav",
    )


@router.get("/{call_id}/provider-recording")
async def get_call_provider_recording(
    call_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> StreamingResponse:
    """Stream the carrier / provider recording from MinIO."""
    org_id = _require_active_org(current_user)
    try:
        call = get_call_log(org_id, call_id)
    except CallLogNotFoundError as exc:
        _raise_call_not_found(exc)

    return _stream_call_artifact(
        call,
        url_field="provider_recording_url",
        missing_detail="Provider recording not found for this call",
        invalid_detail="Invalid provider recording URL on call log",
        default_content_type="audio/wav",
    )


@router.get("/{call_id}/transcript")
async def get_call_transcript(
    call_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> StreamingResponse:
    """Stream the call transcript from MinIO."""
    org_id = _require_active_org(current_user)
    try:
        call = get_call_log(org_id, call_id)
    except CallLogNotFoundError as exc:
        _raise_call_not_found(exc)

    transcript_url = call.get("transcript_url")
    if not transcript_url:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transcript not found for this call",
        )

    parsed = MinIOStorage.parse_minio_url(str(transcript_url))
    if not parsed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid transcript URL on call log",
        )

    bucket_name, object_name = parsed
    storage = MinIOStorage()
    if not storage.object_exists(bucket_name, object_name):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Transcript file not found: {object_name}",
        )

    content_type = _artifact_content_type(object_name, "text/plain; charset=utf-8")
    return _stream_minio_object(bucket_name, object_name, content_type)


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
    campaign_id: str | None = Query(default=None),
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
    current_user: dict[str, Any] = Depends(get_current_user),
) -> CallLogListResponse:
    """List call logs for an organisation (Bearer; must be a member of that org)."""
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
    logs = list_call_logs_by_org(org_id, limit=limit, offset=offset, filters=filters)
    total = count_call_logs(org_id, filters)
    return CallLogListResponse(
        calls=[
            transform_call_log_urls(log, api_prefix=settings.API_V1_PREFIX)
            for log in logs
        ],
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
        doc = get_call_log(org_id, call_id)
    except CallLogNotFoundError as exc:
        _raise_call_not_found(exc)
    return transform_call_log_urls(doc, api_prefix=settings.API_V1_PREFIX)
