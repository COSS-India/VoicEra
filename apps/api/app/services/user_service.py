"""User service: signup, login, profile, org switch, password reset."""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.auth import (
    create_access_token,
    get_password_hash,
    password_problem,
    spend_password_check_time,
    verify_password,
)
from app.config import settings
from app.database import get_database
from app.database_init import ROLE_MEMBER, ROLE_SUPER_ADMIN
from app.models.schemas import UserCreate
from app.services import login_guard, member_service, org_service
from app.services.mail import EmailMessage, templates

from app.rbac import effective_role, invalidate_cache

logger = logging.getLogger(__name__)


def _build_organisations_list(email: str) -> list[dict[str, Any]]:
    memberships = member_service.list_memberships_for_email(email)
    org_ids = [m["org_id"] for m in memberships if m.get("org_id")]
    orgs_by_id = org_service.get_organisations_by_ids(org_ids)
    result: list[dict[str, Any]] = []
    for membership in memberships:
        org_id = membership.get("org_id")
        if not org_id:
            continue
        org = orgs_by_id.get(org_id) or {}
        result.append(
            {
                "org_id": org_id,
                "name": org.get("name", ""),
                "role": effective_role(membership.get("role", ROLE_MEMBER)),
            }
        )
    return result


def _token_payload(email: str, org_id: str, role: str) -> dict[str, Any]:
    return {
        "sub": email,
        "email": email,
        "org_id": org_id,
        "role": role,
    }


def _auth_success_response(
    email: str,
    org_id: str,
    role: str,
    *,
    message: str,
    is_first_login: bool = False,
) -> dict[str, Any]:
    organisations = _build_organisations_list(email)
    access_token = create_access_token(
        data=_token_payload(email, org_id, role),
    )
    user = get_database()["Users"].find_one({"email": email}) or {}
    return {
        "status": "success",
        "message": message,
        "access_token": access_token,
        "token_type": "bearer",
        "org_id": org_id,
        "role": role,
        "name": user.get("name"),
        "organisations": organisations,
        "is_first_login": is_first_login,
    }


def _set_default_org(email: str, org_id: str) -> None:
    """Persist the user's preferred active organisation for future logins."""
    get_database()["Users"].update_one(
        {"email": email},
        {"$set": {"default_org_id": org_id}},
    )


def _set_last_login(email: str) -> None:
    """Record the timestamp of the user's most recent successful login."""
    get_database()["Users"].update_one(
        {"email": email},
        {"$set": {"last_logged_in_at": datetime.now(timezone.utc).isoformat()}},
    )


INVALID_CREDENTIALS = "Incorrect email or password."


def find_user(email: str) -> dict[str, Any] | None:
    """Look a user up by email, ignoring case.

    New accounts are stored lower-case; the case-insensitive fallback keeps
    accounts created before that (with mixed-case emails) able to sign in.
    """
    users = get_database()["Users"]
    normalized = (email or "").strip().lower()
    user = users.find_one({"email": normalized})
    if user:
        return user
    return users.find_one({"email": {"$regex": f"^{re.escape(normalized)}$", "$options": "i"}})


def org_status(org_id: str) -> str:
    """'active', 'suspended', 'offboarded' or 'missing' (VoicEra Secure adopter status)."""
    org = get_database()["Organizations"].find_one({"org_id": org_id}, {"status": 1})
    if not org:
        return "missing"
    return str(org.get("status") or "active")


def _resolve_active_membership(
    email: str,
    user_doc: dict[str, Any],
) -> tuple[dict[str, Any] | None, str | None]:
    """Pick the membership to sign in to and explain when none is usable.

    Prefers the saved default organisation, then the oldest membership, but
    only among adopters that are active. Returns ``(membership, None)`` or
    ``(None, reason)``.
    """
    memberships = member_service.list_memberships_for_email(email)
    if not memberships:
        return None, "Your account isn't a member of any organisation. Ask an admin to invite you."

    statuses = {m["org_id"]: org_status(str(m["org_id"])) for m in memberships}
    usable = [m for m in memberships if statuses.get(m["org_id"]) == "active"]
    if not usable:
        if any(v == "suspended" for v in statuses.values()):
            return None, "Your organisation is suspended. Contact the VoicEra platform team."
        return None, "Your organisation is no longer active on VoicEra."

    preferred = user_doc.get("default_org_id")
    if preferred:
        for membership in usable:
            if membership.get("org_id") == preferred:
                return membership, None
    return usable[0], None


def auth_response_for_membership(
    email: str,
    org_id: str,
    role: str,
    *,
    message: str,
    is_first_login: bool = False,
) -> dict[str, Any]:
    """Issue a JWT after a membership change (join, switch, etc.)."""
    _set_default_org(email, org_id)
    _set_last_login(email)
    return _auth_success_response(
        email,
        org_id,
        role,
        message=message,
        is_first_login=is_first_login,
    )


VERIFICATION_REQUIRED_MESSAGE = "Confirm your email with a code first."
VERIFICATION_EXPIRED_MESSAGE = "Your email confirmation has expired. Send a new code."
ACCOUNT_EXISTS_MESSAGE = "You already have a VoicEra account with this email. Sign in instead."


def _check_sign_up_proof(user_data: UserCreate, existing_user: dict[str, Any] | None, ip: str | None) -> dict[str, Any] | None:
    """The failure that stops this sign-up, or None to go ahead.

    With ``EMAIL_VERIFICATION_REQUIRED`` the verification token proves the
    address, for new and existing accounts alike, so an existing account needs
    no password. Without it, an existing account's password must match, behind
    the sign-in lockout. A new account's password must meet the rules either way.
    """
    # Local import: login_codes imports this module.
    from app.services import login_codes

    if settings.EMAIL_VERIFICATION_REQUIRED:
        token = user_data.email_verification_token or ""
        if not token:
            return {"status": "verification_required", "message": VERIFICATION_REQUIRED_MESSAGE}
        if not login_codes.verification_valid(user_data.email, token):
            return {"status": "verification_expired", "message": VERIFICATION_EXPIRED_MESSAGE}
    elif existing_user:
        try:
            login_guard.check(user_data.email, ip)
        except login_guard.LoginLocked as exc:
            login_guard.record_lockout(user_data.email, ip)
            return {"status": "locked", "message": str(exc), "retry_after": exc.retry_after_seconds}
        stored = existing_user.get("password")
        if not stored or not verify_password(user_data.password or "", stored):
            login_guard.record_failure(user_data.email, ip, reason="Wrong password at sign-up")
            return {"status": "fail", "message": "That password doesn't match your existing account."}

    if not existing_user:
        problem = password_problem(user_data.password or "")
        if problem:
            return {"status": "weak_password", "message": problem}

    # Used last, so a weak password doesn't spend the token.
    if settings.EMAIL_VERIFICATION_REQUIRED and not login_codes.use_verification(
        user_data.email, user_data.email_verification_token or ""
    ):
        return {"status": "verification_expired", "message": VERIFICATION_EXPIRED_MESSAGE}
    return None


def sign_up_user(user_data: UserCreate, *, ip: str | None = None) -> dict[str, Any]:
    """
    Create a new organisation and attach the user as super_admin.

    One Users row per email globally. If the email already has an account, the
    new organisation is added to it; the same account can belong to many
    organisations. See ``_check_sign_up_proof`` for what each case must prove.

    Statuses: success, fail (400), locked (429, with retry_after),
    weak_password (422), verification_required and verification_expired (400)
    and account_exists (409).
    """
    try:
        db = get_database()
        users = db["Users"]
        memberships = db["Memberships"]

        existing_user = find_user(user_data.email)
        failure = _check_sign_up_proof(user_data, existing_user, ip)
        if failure:
            return failure
        verified = settings.EMAIL_VERIFICATION_REQUIRED

        now = datetime.now(timezone.utc).isoformat()
        display_name = (user_data.name or "").strip() or None
        org = org_service.create_organisation(
            name=user_data.organisation_name,
            created_by_email=user_data.email,
        )
        org_id = org["org_id"]

        if existing_user:
            email = str(existing_user["email"])
            patch: dict[str, Any] = {"default_org_id": org_id, "last_logged_in_at": now}
            if display_name and not existing_user.get("name"):
                patch["name"] = display_name
            users.update_one(
                {"email": email},
                {"$set": patch},
            )
            if verified:
                claim_email(email)
            is_first_login = existing_user.get("last_logged_in_at") is None
        else:
            email = user_data.email
            new_user: dict[str, Any] = {
                "email": email,
                "password": get_password_hash(user_data.password or ""),
                "name": display_name,
                "created_at": now,
                "default_org_id": org_id,
                "last_logged_in_at": now,
            }
            if verified:
                new_user["email_verified_at"] = now
            try:
                users.insert_one(new_user)
            except DuplicateKeyError:
                # Two sign-ups for one new address at once: keep the first.
                org_service.delete_organisation(org_id)
                return {"status": "account_exists", "message": ACCOUNT_EXISTS_MESSAGE}
            is_first_login = True

        memberships.insert_one(
            {
                "email": email,
                "org_id": org_id,
                "role": ROLE_SUPER_ADMIN,
                "created_at": now,
            }
        )

        login_guard.clear(user_data.email)
        logger.info("Sign-up created org=%s (new account: %s, verified: %s)", org_id, is_first_login, verified)
        return _auth_success_response(
            email,
            org_id,
            ROLE_SUPER_ADMIN,
            message="Organisation created successfully",
            is_first_login=is_first_login,
        )
    except Exception as exc:
        logger.error("Sign-up failed: %s", type(exc).__name__)
        return {"status": "fail", "message": "We couldn't create your account just now. Try again."}


def validate_user_and_get_token(email: str, password: str, *, ip: str | None = None) -> dict[str, Any]:
    """Validate credentials and return a JWT for the user's default organisation.

    Unknown emails and wrong passwords get the same message so accounts can't
    be discovered by probing. Repeated failures lock the email (and IP) out
    for 15 minutes; see ``login_guard``.
    """
    try:
        email = (email or "").strip().lower()
        try:
            login_guard.check(email, ip)
        except login_guard.LoginLocked as exc:
            login_guard.record_lockout(email, ip)
            return {"status": "locked", "message": str(exc), "retry_after": exc.retry_after_seconds}

        user = find_user(email)
        stored = (user or {}).get("password")
        if not user or not stored:
            spend_password_check_time(password)
        if not user or not stored or not verify_password(password, stored):
            login_guard.record_failure(email, ip, reason="Unknown email" if not user else "Wrong password")
            return {"status": "fail", "message": INVALID_CREDENTIALS}
        email = str(user["email"])

        active, reason = _resolve_active_membership(email, user)
        if not active:
            login_guard.record_failure(email, ip, reason=reason or "No usable organisation")
            return {"status": "forbidden", "message": reason}
        login_guard.clear(email)

        org_id = active["org_id"]
        role = effective_role(active.get("role", ROLE_MEMBER))
        is_first_login = user.get("last_logged_in_at") is None
        # Keep default in sync when falling back to oldest membership
        if user.get("default_org_id") != org_id:
            _set_default_org(email, org_id)
        _set_last_login(email)
        return _auth_success_response(
            email,
            org_id,
            role,
            message="User authenticated successfully",
            is_first_login=is_first_login,
        )
    except Exception as exc:
        logger.error("Error validating user: %s", exc)
        return {"status": "fail", "message": f"Error validating user: {exc}"}


def switch_organisation(email: str, org_id: str) -> dict[str, Any]:
    """Issue a new JWT scoped to a different organisation the user belongs to."""
    try:
        membership = member_service.get_membership(email, org_id)
        if not membership:
            return {
                "status": "fail",
                "message": "Not a member of this organization",
            }
        status_now = org_status(org_id)
        if status_now != "active":
            return {
                "status": "fail",
                "message": (
                    "That organisation is suspended. Contact the VoicEra platform team."
                    if status_now == "suspended"
                    else "That organisation is no longer active on VoicEra."
                ),
            }
        role = effective_role(membership.get("role", ROLE_MEMBER))
        _set_default_org(email, org_id)
        return _auth_success_response(
            email,
            org_id,
            role,
            message="Organisation switched successfully",
        )
    except Exception as exc:
        logger.error("Error switching organisation: %s", exc)
        return {"status": "fail", "message": f"Error switching organisation: {exc}"}


def delete_active_organisation(
    email: str,
    org_id: str,
    role: str,
) -> dict[str, Any]:
    """
    Super-admin deletes an organisation.

    Removes all memberships for that org; user accounts are preserved.
    """
    try:
        if role != ROLE_SUPER_ADMIN:
            return {
                "status": "fail",
                "message": "Only super admins can delete an organisation",
            }

        membership = member_service.get_membership(email, org_id)
        if not membership or membership.get("role") != ROLE_SUPER_ADMIN:
            return {
                "status": "fail",
                "message": "Only a super admin of this organisation can delete it",
            }

        result = org_service.delete_organisation(org_id)
        if result["status"] == "fail":
            return result

        remaining = _build_organisations_list(email)
        if not remaining:
            return {
                "status": "success",
                "message": result["message"],
                "org_id": None,
                "role": None,
                "access_token": None,
                "token_type": None,
                "organisations": [],
            }

        next_org = remaining[0]
        _set_default_org(email, next_org["org_id"])
        return _auth_success_response(
            email,
            next_org["org_id"],
            next_org["role"],
            message=result["message"],
        )
    except Exception as exc:
        logger.error("Error deleting organisation for %s: %s", email, exc)
        return {"status": "fail", "message": f"Error deleting organisation: {exc}"}


def get_profile(email: str, active_org_id: str | None) -> dict[str, Any] | None:
    """Build profile for /users/me using the JWT active org."""
    try:
        user = get_database()["Users"].find_one({"email": email})
        if not user:
            return None

        organisations = _build_organisations_list(email)
        if not organisations:
            return {
                "email": email,
                "name": user.get("name"),
                "org_id": active_org_id or "",
                "role": ROLE_MEMBER,
                "organisation_name": None,
                "organisations": [],
                "created_at": user.get("created_at"),
            }

        active = None
        if active_org_id:
            active = next(
                (o for o in organisations if o["org_id"] == active_org_id),
                None,
            )
        if active is None:
            active = organisations[0]

        return {
            "email": email,
            "name": user.get("name"),
            "org_id": active["org_id"],
            "role": effective_role(active["role"]),
            "organisation_name": active.get("name"),
            "organisations": organisations,
            "created_at": user.get("created_at"),
        }
    except Exception as exc:
        logger.error("Error building profile: %s", exc)
        return None


def list_organisations_for_user(email: str) -> dict[str, Any]:
    """Return organisations for the authenticated user."""
    try:
        organisations = _build_organisations_list(email)
        return {
            "status": "success",
            "organisations": organisations,
            "count": len(organisations),
        }
    except Exception as exc:
        logger.error("Error listing organisations: %s", exc)
        return {"status": "fail", "message": f"Error listing organisations: {exc}"}


RESET_TTL = timedelta(hours=1)
LINK_EXPIRED_MESSAGE = "This link has expired. Reset links work once and last 1 hour."
_LEGACY_RESET_FIELDS = {"reset_token": "", "reset_token_expires": "", "reset_token_used": ""}


def _reset_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def mark_email_verified(email: str) -> None:
    """Record that this address was proven together with the account's current
    password (a reset that just set it, or an emailed invitation joined with it).

    Only fills an empty field, so the first proof's time is kept.
    """
    get_database()["Users"].update_one(
        {"email": email, "email_verified_at": None},
        {"$set": {"email_verified_at": datetime.now(timezone.utc).isoformat()}},
    )


def claim_email(email: str) -> None:
    """Record proof of the address by a code alone (code sign-in, or sign-up with
    a confirmed email).

    On an account that never proved its address, whoever created it may not own
    the address, so the password they chose is removed and their sessions end
    (account pre-hijacking). The owner signs in with codes or sets a password
    through "Forgot password?". Accounts already verified are left as they are.
    """
    result = get_database()["Users"].update_one(
        {"email": email, "email_verified_at": None},
        {
            "$set": {"email_verified_at": datetime.now(timezone.utc).isoformat(), "password_changed_at": int(time.time())},
            "$unset": {"password": ""},
        },
    )
    if result.modified_count:
        invalidate_cache()
        logger.info("First proof of an unverified address: its password was removed and its sessions ended")


def remove_legacy_reset_tokens() -> int:
    """Drop the old plaintext reset-token fields (startup clean-up, safe to repeat)."""
    result = get_database()["Users"].update_many({"reset_token": {"$exists": True}}, {"$unset": _LEGACY_RESET_FIELDS})
    if result.modified_count:
        logger.info("Removed %d old plaintext reset link(s)", result.modified_count)
    return int(result.modified_count)


def request_password_reset(email: str, ip: str | None) -> EmailMessage | None:
    """Store a new reset link for the account and return the email to send.

    Returns None when the address has no account; the caller replies the same
    either way. Raises ``login_codes.CodeError`` when email is off or the
    address or network is over its budget.
    """
    # Local import: login_codes imports this module.
    from app.services import login_codes

    login_codes.check_email_available("reset")
    login_codes.throttle("reset", email, ip)
    user = find_user(email)
    if not user:
        return None
    email = str(user["email"])
    token = secrets.token_urlsafe(32)
    get_database()["Users"].update_one(
        {"email": email},
        {
            "$set": {"reset_token_hash": _reset_hash(token), "reset_token_expires_at": datetime.now(timezone.utc) + RESET_TTL},
            "$unset": _LEGACY_RESET_FIELDS,
        },
    )
    reset_url = f"{settings.FRONTEND_URL.rstrip('/')}/reset-password?token={token}"
    return templates.reset_email(email, reset_url, expires_hours=int(RESET_TTL.total_seconds() // 3600))


def _unexpired_reset(token: str) -> dict[str, Any]:
    return {"reset_token_hash": _reset_hash(token or ""), "reset_token_expires_at": {"$gt": datetime.now(timezone.utc)}}


def check_reset_token(token: str) -> dict[str, Any] | None:
    """The address and expiry behind a usable reset link, or None."""
    if not token or len(token) > 200:
        return None
    user = get_database()["Users"].find_one(_unexpired_reset(token), {"email": 1, "reset_token_expires_at": 1})
    if not user:
        return None
    expires = user["reset_token_expires_at"]
    expires = expires if expires.tzinfo else expires.replace(tzinfo=timezone.utc)
    return {"email": str(user["email"]), "expires_at": expires.isoformat()}


def reset_password_with_token(token: str, new_password: str) -> dict[str, Any]:
    """Set a new password with a reset link, sign out older sessions and sign in.

    Statuses: success (with a session, or only a message when the account has
    no usable organisation), link_expired (400) and weak_password (422).
    """
    problem = password_problem(new_password)
    if problem:
        return {"status": "weak_password", "message": problem}
    if not token or len(token) > 200:
        return {"status": "link_expired", "message": LINK_EXPIRED_MESSAGE}
    users = get_database()["Users"]
    user = users.find_one_and_update(
        _unexpired_reset(token),
        {
            "$set": {"password": get_password_hash(new_password), "password_changed_at": int(time.time())},
            "$unset": {"reset_token_hash": "", "reset_token_expires_at": ""},
        },
        return_document=ReturnDocument.AFTER,
    )
    if user is None:
        return {"status": "link_expired", "message": LINK_EXPIRED_MESSAGE}
    email = str(user["email"])
    mark_email_verified(email)
    login_guard.clear(email.lower())
    invalidate_cache()  # older sessions stop working at once (rbac.authorize)
    from app.services.secure import security_audit

    security_audit.record(
        "auth.password_reset",
        org_id=user.get("default_org_id"),
        actor_type="user",
        actor_id=email,
        outcome="success",
        action="password_reset",
    )
    logger.info("Password reset completed")
    active, reason = _resolve_active_membership(email, user)
    if not active:
        return {"status": "success", "message": f"Your password was changed. {reason}"}
    return auth_response_for_membership(
        email,
        active["org_id"],
        effective_role(active.get("role", ROLE_MEMBER)),
        message="Password changed",
        is_first_login=user.get("last_logged_in_at") is None,
    )
