"""Campaign outbound calling API."""

from __future__ import annotations

import asyncio
import csv
import io
import logging
import uuid
import zipfile
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import Response, StreamingResponse

from app.auth import get_current_user, verify_api_key
from app.constants.campaign import DEFAULT_CAMPAIGN_RETRY_CONFIG
from app.config import settings
from app.database_init import ROLE_ADMIN, ROLE_SUPER_ADMIN
from app.services.eventlog import Actor, Resource, Target, emit_many
from app.services.eventlog.registry import CALL_TRANSCRIPT_DOWNLOADED
from app.models.schemas import (
    CampaignAnalyticsResponse,
    CampaignCallStatusRequest,
    CampaignCsvUploadResponse,
    CampaignProgressResponse,
    CampaignResponse,
    CampaignRunsListResponse,
    CreateCampaignRequest,
    ObdCampaignStatusResponse,
    ObdReportResponse,
    RedialCampaignRequest,
    SuccessResponse,
    UpdateCampaignRequest,
)
from app.services.agent_telephony_service import (
    AgentTelephonyError,
    load_telephony_client,
)
from app.services import agent_service
from app.services.agent_service import AgentNotFoundError
from app.services.call_log_service import (
    CallLogListFilters,
    count_call_logs,
    get_call_analytics,
    get_call_log_by_provider_sid,
    list_call_logs_by_campaign,
    transform_call_log_urls,
)
from app.services.campaign import campaign_repository as repo
from app.services.campaign.campaign_deletion import delete_campaign_for_org
from app.services.campaign.campaign_repository import CampaignNotFoundError, get_org_concurrent_limit
from app.services.campaign.provider_campaign import hooks_for, is_provider_campaign
from app.services.campaign.runner import campaign_runner_service
from app.services.campaign.source_sync_factory import get_sync_service
from app.services.campaign.status_processor import handle_call_terminal
from app.services import phone_number_service
from app.storage.object_storage import ObjectStorage, describe_storage_error

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/campaign", tags=["campaign"])

_DELETE_ROLES = frozenset({ROLE_SUPER_ADMIN, ROLE_ADMIN})


def _require_org(current_user: dict[str, Any]) -> str:
    org_id = current_user.get("org_id")
    if not org_id:
        raise HTTPException(status_code=400, detail="No active organisation in token")
    return str(org_id)


_OBD_CONFLICTS = frozenset({"missing_credentials", "missing_campaign", "missing_dni"})


def _load_campaign_client(org_id: str, campaign: dict[str, Any]) -> Any:
    provider = str(campaign.get("telephony_provider") or "").strip().lower()
    if not provider:
        raise HTTPException(
            status_code=404,
            detail="Provider report is not available for this campaign",
        )
    try:
        return load_telephony_client(org_id, provider)
    except AgentTelephonyError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


async def _call_obd_method(client: Any, method_name: str, **kwargs: Any) -> dict[str, Any]:
    method = getattr(client, method_name, None)
    if not callable(method):
        raise HTTPException(
            status_code=404,
            detail="Provider report is not available for this campaign",
        )
    result = await method(**kwargs)
    if not isinstance(result, dict) or result.get("status") != "success":
        message = "Provider request failed"
        code = ""
        if isinstance(result, dict):
            message = str(result.get("message") or message)
            code = str(result.get("code") or "")
        status_code = 409 if code in _OBD_CONFLICTS else 502
        raise HTTPException(status_code=status_code, detail=message)
    return result


def _require_delete_role(current_user: dict[str, Any]) -> None:
    if current_user.get("role") not in _DELETE_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only admins can delete campaigns",
        )


def _to_campaign_response(doc: dict[str, Any]) -> CampaignResponse:
    return CampaignResponse(
        campaign_id=str(doc["campaign_id"]),
        org_id=str(doc["org_id"]),
        name=str(doc["name"]),
        agent_id=str(doc["agent_id"]),
        telephony_provider=doc.get("telephony_provider"),
        source_type=str(doc.get("source_type") or "csv"),
        source_id=str(doc["source_id"]),
        state=doc.get("state", "created"),
        total_rows=int(doc.get("total_rows") or 0),
        processed_rows=int(doc.get("processed_rows") or 0),
        failed_rows=int(doc.get("failed_rows") or 0),
        rate_limit_per_second=int(doc.get("rate_limit_per_second") or 1),
        retry_config=doc.get("retry_config") or {},
        orchestrator_metadata=doc.get("orchestrator_metadata") or {},
        from_number=doc.get("from_number"),
        created_by=doc.get("created_by"),
        created_at=doc.get("created_at"),
        updated_at=doc.get("updated_at"),
        started_at=doc.get("started_at"),
        completed_at=doc.get("completed_at"),
    )


def _agent_from_numbers(org_id: str, agent_id: str, agent: dict[str, Any]) -> list[str]:
    """CLI numbers attached to the agent (linked + inventory)."""
    numbers: list[str] = []
    linked = agent.get("linked_phone_number")
    if linked:
        numbers.append(str(linked))
    for doc in phone_number_service.list_by_org(org_id):
        if doc.get("agent_id") == agent_id:
            num = doc.get("phone_number")
            if num and str(num) not in numbers:
                numbers.append(str(num))
    return numbers


def _count_agent_from_numbers(org_id: str, agent_id: str) -> int:
    try:
        agent = agent_service.get_agent(org_id, agent_id)
    except AgentNotFoundError:
        agent = {}
    return len(_agent_from_numbers(org_id, agent_id, agent))


def _validate_telephony_agent(org_id: str, agent_id: str) -> dict[str, Any]:
    try:
        agent = agent_service.get_agent(org_id, agent_id)
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if str(agent.get("agent_category") or "") != "telephony":
        raise HTTPException(status_code=422, detail="Campaign requires a telephony agent")
    if not _agent_from_numbers(org_id, agent_id, agent):
        raise HTTPException(
            status_code=422,
            detail="Attach a phone number to this agent before creating a campaign",
        )
    return agent


def _snapshot_telephony_binding(
    org_id: str,
    agent: dict[str, Any],
    from_number_override: str | None,
) -> tuple[str, str]:
    """Freeze provider + CLI on the campaign so dial-time does not re-resolve agent."""
    telephony = agent.get("telephony") or {}
    provider = str(telephony.get("provider") or "").strip().lower()
    if not provider:
        raise HTTPException(
            status_code=422,
            detail="Agent has no telephony provider configured",
        )
    agent_id = str(agent["agent_id"])
    attached = _agent_from_numbers(org_id, agent_id, agent)
    if from_number_override:
        from_number = str(from_number_override).strip()
        if from_number not in attached:
            raise HTTPException(
                status_code=422,
                detail="from_number must be a phone number attached to this agent",
            )
    else:
        from_number = attached[0]
    return provider, from_number


def _validate_max_concurrency(org_id: str, agent_id: str, max_concurrency: int) -> None:
    org_limit = get_org_concurrent_limit(org_id)
    if max_concurrency > org_limit:
        raise HTTPException(
            status_code=400,
            detail=(
                f"max_concurrency ({max_concurrency}) cannot exceed org limit "
                f"({org_limit})"
            ),
        )


@router.post(
    "/upload",
    response_model=CampaignCsvUploadResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_campaign_csv(
    file: UploadFile = File(...),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> CampaignCsvUploadResponse:
    """Upload a campaign contact CSV (same pattern as knowledge PDF upload)."""
    org_id = _require_org(current_user)
    filename = (file.filename or "").strip()
    if not filename.lower().endswith(".csv"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only CSV files are allowed",
        )

    content = await file.read()
    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Empty file",
        )
    if len(content) > settings.CAMPAIGN_MAX_CSV_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=(
                f"File too large (max {settings.CAMPAIGN_MAX_CSV_BYTES // (1024 * 1024)} MB)"
            ),
        )

    safe_name = filename.replace("/", "_").replace("\\", "_")
    source_id = f"campaigns/{org_id}/{uuid.uuid4()}_{safe_name}"
    storage = ObjectStorage()
    try:
        await storage.put_object_bytes(source_id, content, content_type="text/csv")
    except Exception as exc:
        reason = describe_storage_error(exc)
        logger.error(
            "Campaign CSV upload failed org_id=%s bucket=%s key=%s: %s",
            org_id,
            storage.default_bucket,
            source_id,
            reason,
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed to store CSV: {reason}",
        ) from exc

    sync_service = get_sync_service("csv")
    validation = await sync_service.validate_source(source_id, org_id)
    if not validation.is_valid:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=validation.error.message if validation.error else "Invalid CSV",
        )

    rows = validation.rows or []
    phone_idx = (validation.headers or []).index("phone_number")
    contact_rows = sum(
        1
        for row in rows
        if len(row) > phone_idx and str(row[phone_idx]).strip()
    )
    return CampaignCsvUploadResponse(
        source_id=source_id,
        filename=safe_name,
        contact_rows=contact_rows,
    )


@router.post(
    "/create",
    response_model=CampaignResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a campaign",
)
async def create_campaign(
    body: CreateCampaignRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> CampaignResponse:
    """Create an outbound campaign in the caller's organisation.

    The contact source is validated first. The agent's telephony provider and
    caller ID are snapshotted onto the campaign so later dialing does not
    re-resolve them.
    """
    org_id = _require_org(current_user)
    agent = _validate_telephony_agent(org_id, body.agent_id)
    provider, from_number = _snapshot_telephony_binding(
        org_id, agent, body.from_number
    )
    # VI / OBD bulk campaigns are paced by the provider, not VoicERA concurrency.
    is_obd = bool(body.obd_config) or provider == "vi"
    if not is_obd:
        _validate_max_concurrency(org_id, body.agent_id, body.max_concurrency)

    sync_service = get_sync_service(body.source_type)
    validation = await sync_service.validate_source(body.source_id, org_id)
    if not validation.is_valid:
        raise HTTPException(
            status_code=400,
            detail=validation.error.message if validation.error else "Invalid source",
        )

    orchestrator_metadata: dict[str, Any] = {}
    if is_obd:
        if body.obd_config:
            orchestrator_metadata["obd_config"] = body.obd_config.model_dump()
    else:
        orchestrator_metadata["max_concurrency"] = body.max_concurrency
        if body.schedule_config:
            orchestrator_metadata["schedule_config"] = body.schedule_config.model_dump()
        if body.circuit_breaker:
            orchestrator_metadata["circuit_breaker"] = body.circuit_breaker.model_dump()

    retry_config = (
        body.retry_config.model_dump()
        if body.retry_config
        else dict(DEFAULT_CAMPAIGN_RETRY_CONFIG)
    )

    doc = repo.create_campaign(
        {
            "org_id": org_id,
            "name": body.name,
            "agent_id": body.agent_id,
            "telephony_provider": provider,
            "source_type": body.source_type,
            "source_id": body.source_id,
            "rate_limit_per_second": 1 if is_obd else body.rate_limit_per_second,
            "retry_config": (
                dict(DEFAULT_CAMPAIGN_RETRY_CONFIG) if is_obd else retry_config
            ),
            "orchestrator_metadata": orchestrator_metadata,
            "from_number": from_number,
            "created_by": current_user.get("email"),
        }
    )
    return _to_campaign_response(doc)


@router.get("/", include_in_schema=False)
@router.get("", response_model=list[CampaignResponse], summary="List campaigns")
async def list_campaigns(
    current_user: dict[str, Any] = Depends(get_current_user),
) -> list[CampaignResponse]:
    """List campaigns belonging to the caller's active organisation."""
    org_id = _require_org(current_user)
    return [_to_campaign_response(c) for c in repo.list_campaigns(org_id)]


@router.get(
    "/{campaign_id}",
    response_model=CampaignResponse,
    summary="Get a campaign",
)
async def get_campaign(
    campaign_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> CampaignResponse:
    """Fetch one campaign by id.

    The campaign must belong to the caller's organisation.
    """
    org_id = _require_org(current_user)
    try:
        doc = repo.get_campaign_for_org(org_id, campaign_id)
    except CampaignNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return _to_campaign_response(doc)


@router.delete("/{campaign_id}", response_model=SuccessResponse)
async def delete_campaign(
    campaign_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> SuccessResponse:
    """Delete a campaign and purge its contact CSV when unreferenced (admin only)."""
    _require_delete_role(current_user)
    org_id = _require_org(current_user)
    try:
        delete_campaign_for_org(
            org_id=org_id,
            campaign_id=campaign_id,
            actor=str(current_user.get("email") or ""),
        )
    except CampaignNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return SuccessResponse(message=f"Campaign deleted: {campaign_id}")


@router.post("/{campaign_id}/start", summary="Start a campaign")
async def start_campaign(
    campaign_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, str]:
    """Start a campaign that is in the created state.

    Syncs the contact source and begins placing calls. The campaign must
    belong to the caller's organisation.
    """
    org_id = _require_org(current_user)
    try:
        repo.get_campaign_for_org(org_id, campaign_id)
        await campaign_runner_service.start_campaign(campaign_id)
    except CampaignNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"status": "started", "campaign_id": campaign_id}


@router.post("/{campaign_id}/pause", summary="Pause a campaign")
async def pause_campaign(
    campaign_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, str]:
    """Pause a running campaign so no further calls are placed until it is resumed."""
    org_id = _require_org(current_user)
    try:
        repo.get_campaign_for_org(org_id, campaign_id)
        await campaign_runner_service.pause_campaign(campaign_id)
    except CampaignNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"status": "paused", "campaign_id": campaign_id}


@router.post("/{campaign_id}/resume", summary="Resume a campaign")
async def resume_campaign(
    campaign_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, str]:
    """Resume a paused campaign and continue placing calls."""
    org_id = _require_org(current_user)
    try:
        repo.get_campaign_for_org(org_id, campaign_id)
        await campaign_runner_service.resume_campaign(campaign_id)
    except CampaignNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"status": "resumed", "campaign_id": campaign_id}


@router.patch(
    "/{campaign_id}",
    response_model=CampaignResponse,
    summary="Update a campaign",
)
async def update_campaign(
    campaign_id: str,
    body: UpdateCampaignRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> CampaignResponse:
    """Update a campaign's name, rate limit, concurrency, schedule, circuit breaker, or retries.

    The campaign must belong to the caller's organisation.
    """
    org_id = _require_org(current_user)
    try:
        doc = repo.get_campaign_for_org(org_id, campaign_id)
    except CampaignNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    patch: dict[str, Any] = {}
    if body.name is not None:
        patch["name"] = body.name
    if body.rate_limit_per_second is not None:
        patch["rate_limit_per_second"] = body.rate_limit_per_second
    metadata = dict(doc.get("orchestrator_metadata") or {})
    if body.max_concurrency is not None:
        _validate_max_concurrency(org_id, str(doc["agent_id"]), body.max_concurrency)
        metadata["max_concurrency"] = body.max_concurrency
    if body.schedule_config is not None:
        metadata["schedule_config"] = body.schedule_config.model_dump()
    if body.circuit_breaker is not None:
        metadata["circuit_breaker"] = body.circuit_breaker.model_dump()
    if metadata != doc.get("orchestrator_metadata"):
        patch["orchestrator_metadata"] = metadata
    if body.retry_config is not None:
        patch["retry_config"] = body.retry_config.model_dump()

    if patch:
        updated = repo.update_campaign(campaign_id, **patch)
        doc = updated or doc
    return _to_campaign_response(doc)


@router.get(
    "/{campaign_id}/runs",
    response_model=CampaignRunsListResponse,
    summary="List campaign call runs",
)
async def get_campaign_runs(
    campaign_id: str,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    status_filter: str | None = Query(default=None, alias="status"),
    call_response: str | None = Query(default=None),
    created_after: str | None = Query(default=None),
    created_before: str | None = Query(default=None),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> CampaignRunsListResponse:
    """List call logs for a campaign.

    Optional status, call response, and created-at filters narrow the page.
    The campaign must belong to the caller's organisation.
    """
    org_id = _require_org(current_user)
    try:
        repo.get_campaign_for_org(org_id, campaign_id)
    except CampaignNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    filters = CallLogListFilters(
        campaign_id=campaign_id,
        status=status_filter,
        call_response=call_response,
        created_after=created_after,
        created_before=created_before,
    )
    logs = list_call_logs_by_campaign(
        org_id,
        campaign_id,
        limit=limit,
        offset=offset,
        filters=filters,
    )
    total = count_call_logs(org_id, filters)
    return CampaignRunsListResponse(
        calls=[
            transform_call_log_urls(log, api_prefix=settings.API_V1_PREFIX)
            for log in logs
        ],
        limit=limit,
        offset=offset,
        total=total,
    )


@router.get(
    "/{campaign_id}/progress",
    response_model=CampaignProgressResponse,
    summary="Get campaign progress",
)
async def get_campaign_progress(
    campaign_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> CampaignProgressResponse:
    """Return live progress for a campaign, including how many contacts have been processed."""
    org_id = _require_org(current_user)
    try:
        repo.get_campaign_for_org(org_id, campaign_id)
        status_doc = await campaign_runner_service.get_campaign_status(campaign_id)
    except CampaignNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return CampaignProgressResponse(**status_doc)


@router.get(
    "/{campaign_id}/analytics",
    response_model=CampaignAnalyticsResponse,
    summary="Get campaign analytics",
)
async def get_campaign_analytics_route(
    campaign_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> CampaignAnalyticsResponse:
    """Return all-time call analytics and row progress for one campaign.

    The campaign must belong to the caller's organisation.
    """
    org_id = _require_org(current_user)
    try:
        campaign = repo.get_campaign_for_org(org_id, campaign_id)
    except CampaignNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    stats = get_call_analytics(org_id, CallLogListFilters(campaign_id=campaign_id))
    total_rows = int(campaign.get("total_rows") or 0)
    processed_rows = int(campaign.get("processed_rows") or 0)
    failed_rows = int(campaign.get("failed_rows") or 0)
    return CampaignAnalyticsResponse(
        campaign_id=campaign_id,
        state=campaign.get("state", "created"),
        total_rows=total_rows,
        processed_rows=processed_rows,
        failed_rows=failed_rows,
        progress_percentage=(processed_rows / total_rows * 100) if total_rows > 0 else 0.0,
        **stats,
    )


def _obd_campaign_kwargs(campaign: dict[str, Any]) -> dict[str, Any]:
    return {
        "metadata": campaign.get("orchestrator_metadata") or {},
        "from_number": campaign.get("from_number"),
        "started_at": campaign.get("started_at"),
    }


_OBD_CSV_FIELDS = (
    "phone",
    "dial_status",
    "when",
    "duration_seconds",
    "recording_url",
    "provider_call_id",
    "system_call_id",
    "circle",
    "operator",
    "campaign_id",
    "campaign_name",
)


def _provider_call_id(row: dict[str, Any]) -> str:
    return str(row.get("provider_call_id") or "").strip()


def _call_logs_for_rows(
    org_id: str,
    rows: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """History rows keyed by provider call id."""
    found: dict[str, dict[str, Any]] = {}
    for row in rows:
        sid = _provider_call_id(row)
        if not sid or sid in found:
            continue
        log = get_call_log_by_provider_sid(org_id, sid)
        if log:
            found[sid] = log
    return found


def _system_call_id(log: dict[str, Any] | None) -> str:
    if not log:
        return ""
    return str(log.get("call_id") or "").strip()


def _obd_report_csv_text(
    rows: list[dict[str, Any]],
    logs: dict[str, dict[str, Any]] | None = None,
) -> str:
    saved = logs or {}
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(_OBD_CSV_FIELDS)
    for row in rows:
        sid = _provider_call_id(row)
        writer.writerow(
            [
                row.get("phone") or "",
                row.get("dial_status") or "",
                row.get("when") or "",
                "" if row.get("duration_seconds") is None else row.get("duration_seconds"),
                row.get("recording_url") or "",
                sid,
                _system_call_id(saved.get(sid)),
                row.get("circle") or "",
                row.get("operator") or "",
                row.get("campaign_id") or "",
                row.get("campaign_name") or "",
            ]
        )
    return buffer.getvalue()


def _obd_report_csv(
    campaign_id: str,
    rows: list[dict[str, Any]],
    logs: dict[str, dict[str, Any]],
) -> StreamingResponse:
    return StreamingResponse(
        iter([_obd_report_csv_text(rows, logs)]),
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="obd-report-{campaign_id}.csv"'
        },
    )


def _call_filename(call_id: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in call_id.strip())
    return f"calls/{cleaned or 'call'}.txt"


async def _transcript_text(log: dict[str, Any] | None) -> tuple[str, str]:
    """Saved transcript text and its object key, or ``("", "")`` when unavailable."""
    if not log:
        return "", ""
    parsed = ObjectStorage.parse_object_url(str(log.get("transcript_url") or ""))
    if not parsed:
        return "", ""
    bucket, key = parsed
    try:
        data = await ObjectStorage().get_object_bytes(key, bucket_name=bucket)
    except Exception:
        logger.warning(
            "OBD transcript read failed call_id=%s",
            log.get("call_id"),
            exc_info=True,
        )
        return "", ""
    return data.decode("utf-8", errors="replace").strip(), key


def _call_file(
    provider_call_id: str,
    system_call_id: str,
    recording_url: str,
    transcript: str,
) -> str:
    body = (
        f"provider_call_id: {provider_call_id}\n"
        f"system_call_id: {system_call_id}\n"
        f"recording_url: {recording_url}\n"
    )
    if transcript:
        body = f"{body}\n{transcript}\n"
    return body


async def _obd_report_zip(
    campaign_id: str,
    rows: list[dict[str, Any]],
    logs: dict[str, dict[str, Any]],
) -> tuple[Response, list[tuple[str, str]]]:
    """Full CSV in ``csv/``, and one file per call in ``calls/``.

    Also returns ``(call_id, object_key)`` for each bundled transcript.
    """
    buffer = io.BytesIO()
    seen: set[str] = set()
    transcripts: list[tuple[str, str]] = []
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            f"csv/obd-report-{campaign_id}.csv",
            _obd_report_csv_text(rows, logs),
        )
        for row in rows:
            sid = _provider_call_id(row)
            if not sid:
                continue
            log = logs.get(sid)
            system_id = _system_call_id(log)
            name = _call_filename(system_id or sid)
            if name in seen:
                continue
            seen.add(name)
            transcript, object_key = await _transcript_text(log)
            if transcript:
                transcripts.append((system_id or sid, object_key))
            archive.writestr(
                name,
                _call_file(
                    sid,
                    system_id,
                    str(row.get("recording_url") or "").strip(),
                    transcript,
                ),
            )
    response = Response(
        content=buffer.getvalue(),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="obd-report-{campaign_id}.zip"'
        },
    )
    return response, transcripts


def _record_transcript_downloads(
    transcripts: list[tuple[str, str]],
    *,
    org_id: str,
    campaign_id: str,
    campaign: dict[str, Any],
    agent_name_fallback: str | None,
    actor: Actor,
) -> None:
    """Record each bundled transcript as a ``call.transcript.downloaded`` event.

    Every call in a campaign shares its agent, which cannot be changed after the
    campaign is created, so the agent's name is looked up once. If the agent was
    deleted, the name saved on the bundled call logs is used.
    """
    if not transcripts:
        return
    related = [Resource("campaign", campaign_id, campaign.get("name"))]
    agent_id = campaign.get("agent_id")
    if agent_id:
        name = agent_service.agent_name_for_audit(org_id, agent_id, agent_name_fallback)
        related.append(Resource("agent", str(agent_id), name))
    emit_many(
        CALL_TRANSCRIPT_DOWNLOADED,
        org_id=org_id,
        actor=actor,
        related=related,
        items=(
            (Target("call", call_id), {"object_key": object_key})
            for call_id, object_key in transcripts
        ),
    )


@router.get("/{campaign_id}/obd-report", summary="Download an OBD campaign report")
async def get_obd_report_route(
    campaign_id: str,
    report_format: str = Query(
        default="json",
        alias="format",
        description="Report representation: json, csv, or zip.",
    ),
    current_user: dict[str, Any] = Depends(get_current_user),
):
    """Return the outbound-dialer report for a campaign.

    JSON returns summary and rows. CSV is a single file. ZIP contains that CSV
    plus one text file per call. The campaign must belong to the caller's
    organisation.
    """
    if report_format not in {"json", "csv", "zip"}:
        raise HTTPException(status_code=400, detail="format must be json, csv, or zip")
    org_id = _require_org(current_user)
    try:
        campaign = repo.get_campaign_for_org(org_id, campaign_id)
    except CampaignNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    client = _load_campaign_client(org_id, campaign)
    result = await _call_obd_method(
        client, "get_obd_report", **_obd_campaign_kwargs(campaign)
    )
    rows = result.get("rows") if isinstance(result.get("rows"), list) else []
    if report_format in {"csv", "zip"}:
        logs = _call_logs_for_rows(org_id, rows)
        if report_format == "csv":
            return _obd_report_csv(campaign_id, rows, logs)
        response, transcripts = await _obd_report_zip(campaign_id, rows, logs)
        await asyncio.to_thread(
            _record_transcript_downloads,
            transcripts,
            org_id=org_id,
            campaign_id=campaign_id,
            campaign=campaign,
            agent_name_fallback=next(
                (log["agent_name"] for log in logs.values() if log and log.get("agent_name")),
                None,
            ),
            actor=Actor.from_user(current_user),
        )
        return response
    summary = result.get("summary") if isinstance(result.get("summary"), dict) else {}
    return ObdReportResponse(summary=summary, rows=rows)


@router.get(
    "/{campaign_id}/obd-status",
    response_model=ObdCampaignStatusResponse,
    summary="Get OBD campaign status",
)
async def get_obd_status_route(
    campaign_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> ObdCampaignStatusResponse:
    """Return provider-side dial statuses for an outbound-dialer campaign."""
    org_id = _require_org(current_user)
    try:
        campaign = repo.get_campaign_for_org(org_id, campaign_id)
    except CampaignNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    client = _load_campaign_client(org_id, campaign)
    result = await _call_obd_method(
        client,
        "get_obd_status",
        metadata=campaign.get("orchestrator_metadata") or {},
    )
    statuses = result.get("statuses") if isinstance(result.get("statuses"), list) else []
    return ObdCampaignStatusResponse(statuses=statuses)


@router.post(
    "/{campaign_id}/redial",
    response_model=CampaignResponse,
    status_code=201,
    summary="Redial failed campaign contacts",
)
async def redial_campaign(
    campaign_id: str,
    body: RedialCampaignRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> CampaignResponse:
    """Create a child campaign that redials failed contacts from the parent.

    The child inherits the agent, source, rate limit, retry config, and caller
    ID. Returns 400 when the parent has no failed contacts.
    """
    org_id = _require_org(current_user)
    try:
        parent = repo.get_campaign_for_org(org_id, campaign_id)
    except CampaignNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    metadata = dict(parent.get("orchestrator_metadata") or {})
    metadata["parent_campaign_id"] = campaign_id
    metadata.pop("bulk_submit_mode", None)
    metadata.pop("bulk_provider_handles", None)
    metadata.pop("bulk_obd_campaign_ids", None)
    metadata.pop("bulk_provider_call_sid", None)
    metadata.pop("ingest_sent_count", None)
    metadata.pop("bulk_ingest_status", None)

    hooks = hooks_for(parent)
    if hooks is not None and is_provider_campaign(parent):
        client = _load_campaign_client(org_id, parent)
        result = await _call_obd_method(
            client,
            "get_obd_report",
            metadata=parent.get("orchestrator_metadata") or {},
            from_number=parent.get("from_number"),
            started_at=parent.get("started_at"),
        )
        rows = result.get("rows") if isinstance(result.get("rows"), list) else []
        phones = hooks.failed_report_phones(rows)
        if not phones:
            raise HTTPException(status_code=400, detail="No failed contacts to redial")
        child = repo.create_campaign(
            {
                "org_id": org_id,
                "name": body.name,
                "agent_id": parent["agent_id"],
                "telephony_provider": parent.get("telephony_provider"),
                "source_type": parent.get("source_type", "csv"),
                "source_id": parent["source_id"],
                "rate_limit_per_second": parent.get("rate_limit_per_second", 1),
                "retry_config": parent.get("retry_config"),
                "orchestrator_metadata": metadata,
                "from_number": parent.get("from_number"),
                "created_by": current_user.get("email"),
            }
        )
        child_id = str(child["campaign_id"])
        runs = [
            {
                "campaign_id": child_id,
                "source_uuid": f"redial_{campaign_id}_{idx}",
                "context_variables": {"phone_number": phone},
                "state": "queued",
            }
            for idx, phone in enumerate(phones, 1)
        ]
        repo.bulk_create_queued_runs(runs)
        repo.update_campaign(child_id, total_rows=len(runs))
        return _to_campaign_response(repo.get_campaign_by_id(child_id) or child)

    candidates = repo.get_redial_candidates(campaign_id)
    if not candidates:
        raise HTTPException(status_code=400, detail="No failed contacts to redial")

    child = repo.create_campaign(
        {
            "org_id": org_id,
            "name": body.name,
            "agent_id": parent["agent_id"],
            "telephony_provider": parent.get("telephony_provider"),
            "source_type": parent.get("source_type", "csv"),
            "source_id": parent["source_id"],
            "rate_limit_per_second": parent.get("rate_limit_per_second", 1),
            "retry_config": parent.get("retry_config"),
            "orchestrator_metadata": metadata,
            "from_number": parent.get("from_number"),
            "created_by": current_user.get("email"),
        }
    )
    child_id = str(child["campaign_id"])
    runs = []
    for idx, candidate in enumerate(candidates, 1):
        ctx = dict(candidate.get("context_variables") or {})
        runs.append(
            {
                "campaign_id": child_id,
                "source_uuid": f"redial_{campaign_id}_{idx}",
                "context_variables": ctx,
                "state": "queued",
            }
        )
    repo.bulk_create_queued_runs(runs)
    repo.update_campaign(child_id, total_rows=len(runs))
    return _to_campaign_response(repo.get_campaign_by_id(child_id) or child)


@router.get(
    "/{campaign_id}/source-download-url",
    summary="Get the campaign source download URL",
)
async def source_download_url(
    campaign_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, str]:
    """Return a presigned URL for the campaign's original contact source object."""
    org_id = _require_org(current_user)
    try:
        doc = repo.get_campaign_for_org(org_id, campaign_id)
    except CampaignNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    storage = ObjectStorage()
    url = storage.presigned_get_url(str(doc["source_id"]))
    return {"download_url": url}


@router.get("/{campaign_id}/report", summary="Download a campaign call report")
async def campaign_report(
    campaign_id: str,
    created_after: str | None = Query(
        default=None,
        description="ISO-8601 lower bound on created_at (inclusive).",
    ),
    created_before: str | None = Query(
        default=None,
        description="ISO-8601 upper bound on created_at (inclusive).",
    ),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> StreamingResponse:
    """Stream a CSV of call logs for a campaign.

    Optional created_after and created_before bound the rows. The campaign
    must belong to the caller's organisation.
    """
    org_id = _require_org(current_user)
    try:
        repo.get_campaign_for_org(org_id, campaign_id)
    except CampaignNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    filters = CallLogListFilters(
        campaign_id=campaign_id,
        created_after=created_after,
        created_before=created_before,
    )
    page_size = 500

    def generate():
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(
            [
                "call_id",
                "campaign_id",
                "agent_id",
                "from_number",
                "to_number",
                "status",
                "call_response",
                "duration",
                "created_at",
                "recording_url",
                "transcript_url",
            ]
        )
        yield buffer.getvalue()
        buffer.seek(0)
        buffer.truncate(0)

        offset = 0
        while True:
            logs = list_call_logs_by_campaign(
                org_id,
                campaign_id,
                limit=page_size,
                offset=offset,
                filters=filters,
                enrich_campaign_names=False,
            )
            if not logs:
                break
            for log in logs:
                transformed = transform_call_log_urls(
                    log, api_prefix=settings.API_V1_PREFIX
                )
                writer.writerow(
                    [
                        transformed.get("call_id"),
                        campaign_id,
                        transformed.get("agent_id"),
                        transformed.get("from_number"),
                        transformed.get("to_number"),
                        transformed.get("status"),
                        transformed.get("call_response"),
                        transformed.get("duration"),
                        transformed.get("created_at"),
                        transformed.get("recording_url"),
                        transformed.get("transcript_url"),
                    ]
                )
                yield buffer.getvalue()
                buffer.seek(0)
                buffer.truncate(0)
            if len(logs) < page_size:
                break
            offset += page_size

    return StreamingResponse(
        generate(),
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="campaign_{campaign_id}.csv"'
        },
    )


@router.post(
    "/internal/call-status",
    summary="Record a terminal campaign call status",
)
async def internal_call_status(
    body: CampaignCallStatusRequest,
    _: bool = Depends(verify_api_key),
) -> dict[str, str]:
    """Record that a campaign call reached a terminal status.

    Authenticated with X-API-Key. Advances the queued run for that call.
    """
    from app.services.call_log_service import get_call_log, CallLogNotFoundError

    try:
        call_log = get_call_log(body.org_id, body.call_id)
    except CallLogNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    await handle_call_terminal(
        call_id=body.call_id,
        campaign_id=call_log.get("campaign_id"),
        queued_run_id=call_log.get("queued_run_id"),
        call_response=body.call_response or call_log.get("call_response"),
    )
    return {"status": "ok"}
