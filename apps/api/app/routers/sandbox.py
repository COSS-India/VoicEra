"""Sandbox telephony endpoints (BE-6): "Call me" and today's phone time.

Both answer 404 unless the deployment runs sandbox telephony
(``SANDBOX_SHARED_NUMBER`` set). Call status comes from the existing
``GET /calls/{call_id}``.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status

from app.auth import get_current_user
from app.models.schemas import (
    SandboxTelephonyUsageResponse,
    SandboxTestCallRequest,
    SandboxTestCallResponse,
)
from app.services import sandbox_telephony
from app.services.outbound_call_service import OutboundCallError, initiate_outbound_call
from app.config import settings

router = APIRouter(prefix="/sandbox", tags=["sandbox"])


def _require_sandbox() -> None:
    if not sandbox_telephony.enabled():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")


def _org_id(current_user: dict[str, Any]) -> str:
    org_id = current_user.get("org_id")
    if not org_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No active organisation in token")
    return str(org_id)


@router.post(
    "/calls/test",
    response_model=SandboxTestCallResponse,
    status_code=status.HTTP_201_CREATED,
)
async def sandbox_test_call(
    body: SandboxTestCallRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Have ``agent_id`` call ``to_number`` from the shared sandbox number.

    409 ``{"code", "message"}`` with code NUMBER_NOT_ALLOWED, ALREADY_CALLING,
    DAILY_LIMIT or LINES_BUSY when admission refuses the call.
    """
    _require_sandbox()
    org_id = _org_id(current_user)
    try:
        result = await initiate_outbound_call(
            org_id, body.agent_id, body.to_number, require_platform=True
        )
    except sandbox_telephony.SandboxCallRefused as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail()) from exc
    except OutboundCallError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return {"call_id": result["call_id"]}


@router.get("/telephony/usage", response_model=SandboxTelephonyUsageResponse)
async def sandbox_telephony_usage(
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Phone time used today (calls and campaigns), the daily limit, and the next reset."""
    _require_sandbox()
    org_id = _org_id(current_user)
    try:
        used = await sandbox_telephony.phone_time_used(org_id)
    except Exception as exc:
        # Showing zero here would tell the user they have a full day left.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Phone time is unavailable right now",
        ) from exc
    return {
        "used_seconds": round(used, 1),
        "limit_seconds": settings.SANDBOX_TELEPHONY_DAILY_SECONDS,
        "resets_at": sandbox_telephony.resets_at().isoformat(),
    }
