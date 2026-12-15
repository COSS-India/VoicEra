"""User API routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from app.auth import create_access_token, get_current_user, verify_api_key
from app.database_init import ROLE_ADMIN
from app.models.schemas import (
    BotTokenRequest,
    BotTokenResponse,
    CheckEmailResponse,
    ForgotPasswordRequest,
    ResetPasswordRequest,
    SwitchOrganisationRequest,
    UserCreate,
    UserLogin,
    UserLoginResponse,
    UserResponse,
)
from app.rbac import BOT_SERVICE_EMAIL  # synthetic subject for service JWTs
from app.services import login_codes, mail, org_service, sandbox_limits, user_service

router = APIRouter(prefix="/users", tags=["users"])


@router.post("/signup", response_model=UserLoginResponse, status_code=status.HTTP_201_CREATED)
async def sign_up(user_data: UserCreate, request: Request) -> dict[str, Any]:
    """Create a user and organisation; caller becomes super_admin and receives a JWT.

    429 when this IP address already created the sandbox's organisations limit."""
    ip = _request_ip(request)
    try:
        sandbox_limits.check_new_org(ip)
    except sandbox_limits.SandboxLimitError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    result = user_service.sign_up_user(user_data, ip=ip)
    _raise_for_failure(result)
    sandbox_limits.record_org_ip(str(result.get("org_id") or ""), ip)
    return result


def _raise_for_failure(result: dict[str, Any]) -> None:
    """Turn a service's failure status into the matching HTTP error."""
    if result["status"] == "locked":
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=result["message"],
            headers={"Retry-After": str(result.get("retry_after") or 900)},
        )
    if result["status"] == "weak_password":
        raise HTTPException(
            status_code=422,
            detail={"code": "weak_password", "message": result["message"]},
        )
    if result["status"] == "fail":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=result["message"])


class LoginCodeRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)


class LoginCodeVerify(LoginCodeRequest):
    code: str = Field(min_length=6, max_length=12)


def _request_ip(request: Request) -> str | None:
    from app.routers.try_agent import _client_ip

    return _client_ip(request)


@router.post("/login-code")
async def request_login_code(body: LoginCodeRequest, request: Request) -> dict[str, Any]:
    """Email a one-time sign-in code. Never says whether the account exists."""
    try:
        message = login_codes.request_code(body.email, _request_ip(request))
    except login_codes.CodeError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    if not await run_in_threadpool(mail.send, message):
        raise HTTPException(status_code=502, detail="Couldn't send the code just now. Try again in a minute.")
    return {"status": "success", "message": login_codes.SENT_MESSAGE}


@router.post("/login-code/verify", response_model=UserLoginResponse)
async def verify_login_code(body: LoginCodeVerify, request: Request) -> dict[str, Any]:
    """Sign in with the emailed code; a new email gets an account and workspace."""
    try:
        return login_codes.verify_code(body.email, body.code, _request_ip(request))
    except login_codes.CodeError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/login", response_model=UserLoginResponse)
async def login(credentials: UserLogin, request: Request) -> dict[str, Any]:
    """Authenticate and return a JWT for the user's default active organisation.

    401 wrong email or password (one message for both); 429 after repeated
    failures (``Retry-After`` set); 403 when every organisation the user
    belongs to is suspended or offboarded.
    """
    result = user_service.validate_user_and_get_token(
        credentials.email,
        credentials.password,
        ip=_request_ip(request),
    )
    if result["status"] == "locked":
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=result["message"],
            headers={"Retry-After": str(result.get("retry_after") or 900)},
        )
    if result["status"] == "forbidden":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=result["message"])
    if result["status"] == "fail":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=result["message"],
        )
    return result


@router.post("/bot/token", response_model=BotTokenResponse)
async def bot_token(
    body: BotTokenRequest,
    _: bool = Depends(verify_api_key),
) -> dict[str, Any]:
    """Mint an org-scoped JWT for service-to-service callers (Pipecat / voice).

    Authenticated with ``X-API-Key: INTERNAL_API_KEY``. Pass ``org_id`` from
    call/agent context. Use ``access_token`` as ``Authorization: Bearer`` for
    subsequent API calls.
    """
    org = org_service.get_organisation(body.org_id)
    if not org:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Organisation not found: {body.org_id}",
        )

    access_token = create_access_token(
        data={
            "sub": BOT_SERVICE_EMAIL,
            "email": BOT_SERVICE_EMAIL,
            "org_id": body.org_id,
            "role": ROLE_ADMIN,
        },
    )
    return {
        "access_token": access_token,
        "token_type": "bearer",
        "org_id": body.org_id,
        "role": ROLE_ADMIN,
    }


@router.post("/switch-organisation", response_model=UserLoginResponse)
async def switch_organisation(
    body: SwitchOrganisationRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Issue a new JWT scoped to another organisation the user belongs to."""
    result = user_service.switch_organisation(current_user["email"], body.org_id)
    if result["status"] == "fail":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=result["message"],
        )
    return result


@router.get("/organisations", response_model=dict[str, Any])
async def list_organisations(
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """List organisations the authenticated user belongs to."""
    result = user_service.list_organisations_for_user(current_user["email"])
    if result["status"] == "fail":
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=result["message"],
        )
    return result


@router.get("/me", response_model=UserResponse)
async def get_current_user_info(
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Return the authenticated user's profile for the active organisation."""
    profile = user_service.get_profile(
        current_user["email"],
        current_user.get("org_id"),
    )
    if not profile:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )
    return profile


@router.get("/check/{email}", response_model=CheckEmailResponse)
async def check_user_join_eligibility(
    email: str,
    org_id: str | None = Query(
        None,
        description="Organisation id when checking invite eligibility",
    ),
) -> dict[str, Any]:
    """Public helper: whether an email exists and is already in the organisation."""
    return user_service.check_email_for_org(email, org_id)


@router.get("/{email}", response_model=UserResponse)
async def get_user(
    email: str,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Get user profile by email (self only)."""
    if current_user["email"] != email:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to access this user's data",
        )

    profile = user_service.get_profile(email, current_user.get("org_id"))
    if not profile:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )
    return profile


@router.post("/forgot-password", response_model=dict[str, Any])
async def forgot_password(request: ForgotPasswordRequest) -> dict[str, Any]:
    """Request a password-reset email (public)."""
    result, message = user_service.request_password_reset(request.email)
    if result["status"] == "fail":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=result["message"],
        )
    if message is not None and not await run_in_threadpool(mail.send, message):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Failed to send password reset email. Please try again.",
        )
    return result


@router.post("/reset-password", response_model=dict[str, Any])
async def reset_password(request: ResetPasswordRequest) -> dict[str, Any]:
    """Reset password using a reset token (public)."""
    result = user_service.reset_password_with_token(
        request.token,
        request.new_password,
    )
    _raise_for_failure(result)
    return result
