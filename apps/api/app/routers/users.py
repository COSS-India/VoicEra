"""User API routes."""

from __future__ import annotations

from typing import Any

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Request,
    status,
)
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field, field_validator

from app.auth import (
    BOT_SERVICE_EMAIL,
    create_access_token,
    get_current_user,
    verify_api_key,
)
from app.config import settings
from app.database_init import ROLE_ADMIN
from app.models.schemas import (
    AuthOptions,
    BotTokenRequest,
    BotTokenResponse,
    ForgotPasswordRequest,
    NormalizedEmail,
    ResetPasswordRequest,
    ResetTokenCheck,
    SignupVerification,
    SwitchOrganisationRequest,
    UserCreate,
    UserLogin,
    UserLoginResponse,
    UserResponse,
)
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


# Failures the frontend tells apart by ``detail.code``.
_CODED_FAILURES = {
    "weak_password": 422,
    "same_password": 422,
    "link_expired": status.HTTP_400_BAD_REQUEST,
    "verification_required": status.HTTP_400_BAD_REQUEST,
    "verification_expired": status.HTTP_400_BAD_REQUEST,
    "account_exists": status.HTTP_409_CONFLICT,
}


def _raise_for_failure(result: dict[str, Any]) -> None:
    """Turn a service's failure status into the matching HTTP error."""
    if result["status"] == "locked":
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=result["message"],
            headers={"Retry-After": str(result.get("retry_after") or 900)},
        )
    coded = _CODED_FAILURES.get(result["status"])
    if coded:
        raise HTTPException(status_code=coded, detail={"code": result["status"], "message": result["message"]})
    if result["status"] == "fail":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=result["message"])


class LoginCodeRequest(BaseModel):
    email: NormalizedEmail


class LoginCodeVerify(LoginCodeRequest):
    code: str = Field(max_length=20)

    @field_validator("code")
    @classmethod
    def _six_digits(cls, value: str) -> str:
        digits = value.replace(" ", "").replace("-", "")
        # ASCII only: str.isdigit() also accepts digits like "١" and "²".
        if len(digits) != 6 or not (digits.isascii() and digits.isdigit()):
            raise ValueError("Enter the 6-digit code from the email.")
        return digits


def _code_error(exc: login_codes.CodeError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.detail(), headers=exc.headers())


def _code_sent(email: str) -> dict[str, Any]:
    minutes = int(login_codes.CODE_TTL.total_seconds() // 60)
    return {
        "status": "success",
        "message": f"We sent a 6-digit code to {email}. It expires in {minutes} minutes.",
        "expires_in": int(login_codes.CODE_TTL.total_seconds()),
        "resend_after": int(login_codes.RESEND_WAIT.total_seconds()),
    }


def _request_ip(request: Request) -> str | None:
    from app.routers.try_agent import _client_ip

    return _client_ip(request)


@router.post("/login-code")
async def request_login_code(
    body: LoginCodeRequest, request: Request, background_tasks: BackgroundTasks
) -> dict[str, Any]:
    """Email a one-time sign-in code to an existing account.

    The reply, and how long it takes, is the same whether or not the address
    has an account: the email goes out after the response.
    """
    try:
        message = login_codes.request_sign_in_code(body.email, _request_ip(request))
    except login_codes.CodeError as exc:
        raise _code_error(exc) from exc
    if message is not None:
        background_tasks.add_task(mail.send, message)
    return _code_sent(body.email)


@router.post("/login-code/verify", response_model=UserLoginResponse)
async def verify_login_code(body: LoginCodeVerify, request: Request) -> dict[str, Any]:
    """Sign in with the emailed code. Never creates an account."""
    try:
        return login_codes.sign_in_with_code(body.email, body.code, _request_ip(request))
    except login_codes.CodeError as exc:
        raise _code_error(exc) from exc


@router.post("/signup-code")
async def request_signup_code(body: LoginCodeRequest, request: Request) -> dict[str, Any]:
    """Email a code that confirms the address before sign-up.

    Every address gets one, so the reply never says whether an account exists;
    the send is awaited so a failure can be reported.
    """
    try:
        message = login_codes.request_sign_up_code(body.email, _request_ip(request))
    except login_codes.CodeError as exc:
        raise _code_error(exc) from exc
    if not await run_in_threadpool(mail.send, message):
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={"code": "email_failed", "message": login_codes.EMAIL_FAILED_MESSAGE},
        )
    return _code_sent(body.email)


@router.post("/signup-code/verify", response_model=SignupVerification)
async def verify_signup_code(body: LoginCodeVerify, request: Request) -> dict[str, Any]:
    """Trade a right sign-up code for a one-time token that ``/signup`` accepts."""
    try:
        return login_codes.verify_sign_up_code(body.email, body.code, _request_ip(request))
    except login_codes.CodeError as exc:
        raise _code_error(exc) from exc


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


@router.get("/auth-options", response_model=AuthOptions)
async def auth_options() -> dict[str, Any]:
    """Public: which email features the sign-in and sign-up pages may offer."""
    return {
        "email_enabled": mail.is_configured(),
        "email_verification_required": settings.EMAIL_VERIFICATION_REQUIRED,
    }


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
async def forgot_password(
    body: ForgotPasswordRequest, request: Request, background_tasks: BackgroundTasks
) -> dict[str, Any]:
    """Email a reset link. Same reply, and timing, whether or not the address has an account."""
    try:
        message = user_service.request_password_reset(body.email, _request_ip(request))
    except login_codes.CodeError as exc:
        raise _code_error(exc) from exc
    if message is not None:
        background_tasks.add_task(mail.send, message)
    return {
        "status": "success",
        "message": f"If an account uses {body.email}, a reset link is on its way. It works once and expires in 1 hour.",
    }


@router.post("/reset-password/check")
async def check_reset_link(body: ResetTokenCheck) -> dict[str, Any]:
    """Public: the address behind a usable reset link, so the page can show it."""
    found = user_service.check_reset_token(body.token)
    if not found:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "link_expired", "message": user_service.LINK_EXPIRED_MESSAGE},
        )
    return found


@router.post("/reset-password", response_model=UserLoginResponse)
async def reset_password(body: ResetPasswordRequest) -> dict[str, Any]:
    """Set a new password with a reset link; signs in and signs out older sessions."""
    result = user_service.reset_password_with_token(
        body.token,
        body.new_password,
    )
    _raise_for_failure(result)
    return result
