"""One-time codes sent by email: signing in now, confirming an address at sign-up later.

- A 6-digit code, stored only as a keyed hash, valid for ``CODE_TTL`` and for
  ``MAX_ATTEMPTS`` guesses. A new code replaces the earlier one of the same kind.
- Each kind of email (sign-in code, sign-up code, reset link) has its own budget:
  ``MAX_SENDS_PER_EMAIL`` per address and ``MAX_SENDS_PER_IP`` per network in
  ``SEND_WINDOW``, and at least ``RESEND_WAIT`` between two to one address.
- Codes never create accounts. For an address with no account the code is
  stored but never sent, so every address gets the same replies.
- An attempt is reserved with one atomic update before the code is compared,
  and a right code is used up with one atomic delete, so parallel requests
  can't get extra guesses or reuse a code.
- Wrong codes count toward the sign-in lockout (``login_guard``), which is also
  checked before a code is sent.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from pymongo import ReturnDocument

from app.config import settings
from app.database import get_database
from app.rbac import effective_role
from app.services import login_guard, mail, sandbox_limits, user_service
from app.services.mail import EmailMessage, templates

logger = logging.getLogger(__name__)

COLLECTION = "LoginCodes"
CODE_TTL = timedelta(minutes=10)
MAX_ATTEMPTS = 5
SEND_WINDOW = timedelta(minutes=15)
RESEND_WAIT = timedelta(seconds=30)
VERIFICATION_TTL = timedelta(minutes=30)
MAX_SENDS_PER_EMAIL = 5
MAX_SENDS_PER_IP = 20

CodePurpose = Literal["signin", "signup"]
SendPurpose = Literal["signin", "signup", "reset"]

_TOO_MANY = {
    "signin": "Too many codes requested. Try again in {wait}.",
    "signup": "Too many codes requested. Try again in {wait}.",
    "reset": "Too many reset emails requested. Try again in {wait}.",
}
_EMAIL_UNAVAILABLE = {
    "signin": "We couldn't send the email just now. Try again, or sign in with your password.",
    "signup": "We couldn't send the email just now. Try again later.",
    "reset": "We couldn't send the email just now. Try again later.",
}
CODE_EXPIRED_MESSAGE = "That code has stopped working. Send a new one."
EMAIL_FAILED_MESSAGE = "We couldn't send the email just now. Try again in a minute."


class CodeError(Exception):
    """A refusal with a machine-readable ``code`` the frontend can act on."""

    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 400,
        *,
        retry_after: int | None = None,
        tries_left: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.retry_after = retry_after
        self.tries_left = tries_left

    def detail(self) -> dict[str, Any]:
        detail: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.tries_left is not None:
            detail["tries_left"] = self.tries_left
        if self.retry_after:
            detail["retry_after"] = self.retry_after
        return detail

    def headers(self) -> dict[str, str] | None:
        return {"Retry-After": str(self.retry_after)} if self.retry_after else None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _hash(email: str, code: str) -> str:
    key = (settings.SECRET_KEY or "").encode()
    return hmac.new(key, f"{email}:{code}".encode(), hashlib.sha256).hexdigest()


def _plural(count: int, word: str, plural: str | None = None) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {plural or word + 's'}"


_indexes_ready = False


def _collection():
    global _indexes_ready
    col = get_database()[COLLECTION]
    if not _indexes_ready:
        col.create_index([("kind", 1), ("email", 1)], name="kind_email_index")
        col.create_index("expires_at", name="expires_ttl", expireAfterSeconds=0)
        col.create_index("at", name="at_ttl", expireAfterSeconds=int(SEND_WINDOW.total_seconds()))
        _indexes_ready = True
    return col


def check_email_available(purpose: SendPurpose) -> None:
    if not mail.is_configured():
        raise CodeError("email_unavailable", _EMAIL_UNAVAILABLE[purpose], 503)


def check_lockout(email: str, ip: str | None) -> None:
    try:
        login_guard.check(email, ip)
    except login_guard.LoginLocked as exc:
        raise CodeError("locked", str(exc), 429, retry_after=exc.retry_after_seconds) from exc


def throttle(purpose: SendPurpose, email: str, ip: str | None) -> None:
    """Refuse a send over this kind's budget, or too soon after the last one; else record it."""
    col = _collection()
    now = _now()
    since = now - SEND_WINDOW
    to_address = list(
        col.find({"kind": "send", "purpose": purpose, "email": email, "at": {"$gte": since}}, {"at": 1}).sort("at", 1)
    )
    if to_address:
        wait = int((_aware(to_address[-1]["at"]) + RESEND_WAIT - now).total_seconds())
        if wait > 0:
            raise CodeError(
                "resend_too_soon", f"Wait {_plural(wait, 'second')} before asking again.", 429, retry_after=wait
            )
    from_network = (
        list(col.find({"kind": "send", "purpose": purpose, "ip": ip, "at": {"$gte": since}}, {"at": 1}).sort("at", 1))
        if ip
        else []
    )
    for sends, limit in ((to_address, MAX_SENDS_PER_EMAIL), (from_network, MAX_SENDS_PER_IP)):
        if len(sends) >= limit:
            retry = max(int((_aware(sends[-limit]["at"]) + SEND_WINDOW - now).total_seconds()), 1)
            minutes = max(1, round(retry / 60))
            raise CodeError(
                "too_many_requests",
                _TOO_MANY[purpose].format(wait=_plural(minutes, "minute")),
                429,
                retry_after=retry,
            )
    col.insert_one({"kind": "send", "purpose": purpose, "email": email, "ip": ip, "at": now})


def issue_code(email: str, purpose: CodePurpose, ip: str | None) -> str:
    """Check email, the lockout and the budget, then store a new code and return it."""
    check_email_available(purpose)
    check_lockout(email, ip)
    throttle(purpose, email, ip)
    code = f"{secrets.randbelow(1_000_000):06d}"
    col = _collection()
    col.delete_many({"kind": "code", "purpose": purpose, "email": email})
    col.insert_one(
        {
            "kind": "code",
            "purpose": purpose,
            "email": email,
            "code_hash": _hash(email, code),
            "attempts": 0,
            "expires_at": _now() + CODE_TTL,
        }
    )
    return code


def code_message(email: str, code: str, purpose: CodePurpose) -> EmailMessage:
    return templates.code_email(email, code, purpose, expires_minutes=int(CODE_TTL.total_seconds() // 60))


def request_sign_in_code(email: str, ip: str | None) -> EmailMessage | None:
    """Store a sign-in code. Returns the email to send, or None when the
    address has no account (the code then exists but is never sent)."""
    code = issue_code(email, "signin", ip)
    if user_service.find_user(email) is None:
        return None
    return code_message(email, code, "signin")


def verify_code(email: str, code: str, purpose: CodePurpose, ip: str | None) -> None:
    """Use up a right code, or raise ``wrong_code`` / ``code_expired`` / ``locked``."""
    check_lockout(email, ip)
    col = _collection()
    doc = col.find_one_and_update(
        {
            "kind": "code",
            "purpose": purpose,
            "email": email,
            "expires_at": {"$gt": _now()},
            "attempts": {"$lt": MAX_ATTEMPTS},
        },
        {"$inc": {"attempts": 1}},
        return_document=ReturnDocument.AFTER,
    )
    if doc is None:
        raise CodeError("code_expired", CODE_EXPIRED_MESSAGE)
    if not hmac.compare_digest(doc["code_hash"], _hash(email, code)):
        login_guard.record_failure(email, ip, reason="Wrong email code")
        tries_left = MAX_ATTEMPTS - int(doc["attempts"])
        if tries_left <= 0:
            raise CodeError("code_expired", CODE_EXPIRED_MESSAGE)
        raise CodeError("wrong_code", f"That code isn't right. {_plural(tries_left, 'try', 'tries')} left.", tries_left=tries_left)
    if col.delete_one({"_id": doc["_id"]}).deleted_count != 1:
        raise CodeError("code_expired", CODE_EXPIRED_MESSAGE)  # a parallel request used it
    login_guard.clear(email)


def sign_in_with_code(email: str, code: str, ip: str | None) -> dict[str, Any]:
    """Sign in an existing account with its emailed code. Never creates an account."""
    verify_code(email, code, "signin", ip)
    user = user_service.find_user(email)
    if user is None:  # only possible by guessing a code that was never sent
        raise CodeError("code_expired", CODE_EXPIRED_MESSAGE)
    email = str(user["email"])
    user_service.mark_email_verified(email)
    active, reason = user_service._resolve_active_membership(email, user)
    if not active:
        raise CodeError("no_organisation", reason or "Your account has no active workspace.", 403)
    role = effective_role(active.get("role", "member"))
    return user_service.auth_response_for_membership(
        email, active["org_id"], role, message="Signed in", is_first_login=user.get("last_logged_in_at") is None
    )


def request_sign_up_code(email: str, ip: str | None) -> EmailMessage:
    """Store a sign-up code and return the email to send. Every address gets
    one, so the reply never says whether an account exists. A network at its
    organisation limit is refused here, before the person types a code."""
    check_email_available("signup")
    try:
        sandbox_limits.check_new_org(ip)
    except sandbox_limits.SandboxLimitError as exc:
        raise CodeError("org_limit", str(exc), exc.status_code) from exc
    code = issue_code(email, "signup", ip)
    return code_message(email, code, "signup")


def verify_sign_up_code(email: str, code: str, ip: str | None) -> dict[str, Any]:
    """Trade a right sign-up code for a one-time verification token.

    The token is 32 random bytes; only its SHA-256 hash is stored, so it can
    prove the address once to ``/users/signup`` and nothing else (it is not a
    JWT, which ``authorize()`` would accept as a session).
    """
    verify_code(email, code, "signup", ip)
    token = secrets.token_urlsafe(32)
    col = _collection()
    col.delete_many({"kind": "verification", "email": email})
    col.insert_one(
        {"kind": "verification", "email": email, "token_hash": _token_hash(token), "expires_at": _now() + VERIFICATION_TTL}
    )
    return {
        "status": "success",
        "email_verification_token": token,
        "expires_in": int(VERIFICATION_TTL.total_seconds()),
        "account_exists": user_service.find_user(email) is not None,
    }


def _verification_filter(email: str, token: str) -> dict[str, Any]:
    return {"kind": "verification", "email": email, "token_hash": _token_hash(token), "expires_at": {"$gt": _now()}}


def verification_valid(email: str, token: str) -> bool:
    """Whether the token proves this address, without using it up."""
    return bool(token) and _collection().find_one(_verification_filter(email, token), {"_id": 1}) is not None


def use_verification(email: str, token: str) -> bool:
    """Use the token up. False when it was invalid or a parallel request used it."""
    return bool(token) and _collection().delete_one(_verification_filter(email, token)).deleted_count == 1
