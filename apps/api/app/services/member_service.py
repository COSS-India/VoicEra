"""Membership operations: join by invitation, list, assign-admin, remove."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from app.auth import get_password_hash, password_problem, verify_password
from app.database import get_database
from app.database_init import ROLE_ADMIN, ROLE_MEMBER, ROLE_SUPER_ADMIN
from app.rbac import ASSIGNABLE_ROLES, effective_role, invalidate_cache
from app.models.schemas import AssignAdminRequest, RemoveMemberRequest
from app.services import login_guard, org_service

logger = logging.getLogger(__name__)


def _find_user(email: str) -> dict[str, Any] | None:
    from app.services.user_service import find_user  # local import: user_service imports this module

    return find_user(email)


def get_membership(email: str, org_id: str, *, strict: bool = False) -> dict[str, Any] | None:
    """Return a membership document or None.

    With ``strict=True`` database errors propagate instead of reading as "no
    membership", for callers that must not turn an outage into a 403.
    """
    try:
        doc = get_database()["Memberships"].find_one({"email": email, "org_id": org_id})
        if not doc:
            return None
        doc.pop("_id", None)
        return doc
    except Exception as exc:
        if strict:
            raise
        logger.error("Error fetching membership: %s", exc)
        return None


def list_memberships_for_email(email: str) -> list[dict[str, Any]]:
    """All memberships for a user, oldest first."""
    try:
        cursor = get_database()["Memberships"].find({"email": email}).sort("created_at", 1)
        rows: list[dict[str, Any]] = []
        for doc in cursor:
            doc.pop("_id", None)
            rows.append(doc)
        return rows
    except Exception as exc:
        logger.error("Error listing memberships for %s: %s", email, exc)
        return []


def count_super_admins(org_id: str) -> int:
    """Count super_admin memberships in an organisation."""
    return get_database()["Memberships"].count_documents(
        {"org_id": org_id, "role": ROLE_SUPER_ADMIN}
    )


def join_organisation(
    email: str,
    password: str,
    org_id: str,
    role: str = ROLE_MEMBER,
    *,
    name: str | None = None,
    ip: str | None = None,
    email_proven: bool = False,
) -> dict[str, Any]:
    """Accept an invitation: create the account (or verify its password) and add the membership.

    An existing account's password check goes through the sign-in lockout.
    ``email_proven`` (the invitation was emailed) marks the address verified.
    Statuses: success, fail (400), locked (429, with retry_after), weak_password (422).
    """
    try:
        org = org_service.get_organisation(org_id)
        if not org:
            return {"status": "fail", "message": "Organization not found"}
        if str(org.get("status") or "active") != "active":
            return {"status": "fail", "message": "This organisation isn't accepting new members right now."}

        db = get_database()
        users = db["Users"]
        memberships = db["Memberships"]

        if memberships.find_one({"email": email, "org_id": org_id}):
            return {
                "status": "fail",
                "message": "User is already a member of this organization",
            }

        existing_user = _find_user(email)
        now = datetime.now(timezone.utc).isoformat()
        is_new_user = existing_user is None
        display_name = (name or "").strip() or None

        if existing_user:
            try:
                login_guard.check(email, ip)
            except login_guard.LoginLocked as exc:
                login_guard.record_lockout(email, ip)
                return {"status": "locked", "message": str(exc), "retry_after": exc.retry_after_seconds}
            stored = existing_user.get("password")
            if not stored or not verify_password(password, stored):
                login_guard.record_failure(email, ip, reason="Wrong password when joining")
                return {
                    "status": "fail",
                    "message": "That password doesn't match your existing account.",
                }
            login_guard.clear(email)
            email = str(existing_user["email"])
            if email_proven:
                # Local import: user_service imports this module.
                from app.services.user_service import mark_email_verified

                mark_email_verified(email)
            if memberships.find_one({"email": email, "org_id": org_id}):
                return {"status": "fail", "message": "User is already a member of this organization"}
            if display_name and not existing_user.get("name"):
                users.update_one({"email": email}, {"$set": {"name": display_name}})
        else:
            problem = password_problem(password)
            if problem:
                return {"status": "weak_password", "message": problem}
            new_user: dict[str, Any] = {
                "email": email,
                "password": get_password_hash(password),
                "name": display_name,
                "created_at": now,
                "default_org_id": org_id,
            }
            if email_proven:
                new_user["email_verified_at"] = now
            users.insert_one(new_user)

        memberships.insert_one(
            {
                "email": email,
                "org_id": org_id,
                "role": role,
                "created_at": now,
            }
        )
        logger.info("Joined org %s by invitation (new account: %s)", org_id, is_new_user)
        user = users.find_one({"email": email}) or {}
        return {
            "status": "success",
            "message": "Joined organisation successfully",
            "email": email,
            "name": user.get("name"),
            "org_id": org_id,
            "role": role,
            "is_first_login": is_new_user,
        }
    except Exception as exc:
        logger.error("Joining an organisation failed: %s", type(exc).__name__)
        return {"status": "fail", "message": "We couldn't add you to the organisation just now. Try again."}


def get_members_by_org(org_id: str) -> dict[str, Any]:
    """List memberships for an organisation."""
    try:
        members: list[dict[str, Any]] = []
        cursor = get_database()["Memberships"].find({"org_id": org_id}).sort(
            "created_at", 1
        )
        for doc in cursor:
            members.append(
                {
                    "email": doc.get("email"),
                    "role": effective_role(doc.get("role", ROLE_MEMBER)),
                    "created_at": doc.get("created_at"),
                }
            )
        return {"status": "success", "members": members, "count": len(members)}
    except Exception as exc:
        logger.error("Error fetching members: %s", exc)
        return {"status": "fail", "message": f"Error fetching members: {exc}"}


def assign_admin(
    request: AssignAdminRequest,
    caller_email: str,
    org_id: str,
    caller_role: str,
) -> dict[str, Any]:
    """Promote a member to admin (super_admin only)."""
    try:
        if caller_role != ROLE_SUPER_ADMIN:
            return {
                "status": "fail",
                "message": "Only super admins can assign admins",
            }

        if request.email == caller_email:
            return {"status": "fail", "message": "Cannot change your own role this way"}

        memberships = get_database()["Memberships"]
        target = memberships.find_one({"email": request.email, "org_id": org_id})
        if not target:
            return {"status": "fail", "message": "Member not found in this organization"}

        if target.get("role") == ROLE_SUPER_ADMIN:
            return {
                "status": "fail",
                "message": "Cannot change role of a super admin",
            }

        if target.get("role") == ROLE_ADMIN:
            return {"status": "success", "message": "User is already an admin"}

        memberships.update_one(
            {"email": request.email, "org_id": org_id},
            {"$set": {"role": ROLE_ADMIN}},
        )
        logger.info(
            "Assigned admin in org %s: %s (by %s)",
            org_id,
            request.email,
            caller_email,
        )
        return {"status": "success", "message": "Member promoted to admin"}
    except Exception as exc:
        logger.error("Error assigning admin: %s", exc)
        return {"status": "fail", "message": f"Error assigning admin: {exc}"}


def set_role(
    target_email: str,
    new_role: str,
    *,
    caller_email: str,
    caller_role: str,
    org_id: str,
) -> dict[str, Any]:
    """Change a member's role.

    The Super admin can assign any role except Super admin. Admins can assign
    every role except Admin, and cannot change another Admin. Nobody changes
    their own role or the Super admin's.
    """
    if new_role not in ASSIGNABLE_ROLES:
        return {"status": "fail", "message": f"Unknown role: {new_role}"}
    if target_email == caller_email:
        return {"status": "fail", "message": "You can't change your own role"}
    if caller_role not in {ROLE_SUPER_ADMIN, ROLE_ADMIN}:
        return {"status": "fail", "message": "Only the Super admin and Admins can change roles"}
    memberships = get_database()["Memberships"]
    target = memberships.find_one({"email": target_email, "org_id": org_id})
    if not target:
        return {"status": "fail", "message": "Member not found in this organization"}
    current = str(effective_role(target.get("role")) or ROLE_MEMBER)
    if current == ROLE_SUPER_ADMIN:
        return {"status": "fail", "message": "The Super admin's role can't be changed"}
    if caller_role == ROLE_ADMIN and (current == ROLE_ADMIN or new_role == ROLE_ADMIN):
        return {"status": "fail", "message": "Only the Super admin can grant or change the Admin role"}
    if current == new_role:
        return {"status": "success", "message": "Role unchanged", "role": new_role, "previous_role": current}
    memberships.update_one({"email": target_email, "org_id": org_id}, {"$set": {"role": new_role}})
    invalidate_cache()
    logger.info("Role change in org %s: %s %s -> %s (by %s)", org_id, target_email, current, new_role, caller_email)
    return {"status": "success", "message": "Role updated", "role": new_role, "previous_role": current}


def remove_member(
    request: RemoveMemberRequest,
    caller_email: str,
    org_id: str,
    caller_role: str,
) -> dict[str, Any]:
    """Remove a membership. Admins can't remove the Super admin or other Admins."""
    try:
        if caller_role not in {ROLE_SUPER_ADMIN, ROLE_ADMIN}:
            return {
                "status": "fail",
                "message": "Only the Super admin and Admins can remove members",
            }

        if request.email == caller_email:
            return {"status": "fail", "message": "Cannot remove yourself"}

        db = get_database()
        memberships = db["Memberships"]
        target = memberships.find_one({"email": request.email, "org_id": org_id})
        if not target:
            return {"status": "fail", "message": "Member not found in this organization"}

        if caller_role == ROLE_ADMIN and target.get("role") in {ROLE_SUPER_ADMIN, ROLE_ADMIN}:
            return {"status": "fail", "message": "Admins can't remove the Super admin or other Admins"}

        if target.get("role") == ROLE_SUPER_ADMIN:
            if count_super_admins(org_id) <= 1:
                return {
                    "status": "fail",
                    "message": "Cannot remove the last super admin",
                }

        result = memberships.delete_one({"email": request.email, "org_id": org_id})
        if result.deleted_count == 0:
            return {"status": "fail", "message": "Failed to remove member"}

        remaining = memberships.count_documents({"email": request.email})
        if remaining == 0:
            db["Users"].delete_one({"email": request.email})

        logger.info(
            "Removed %s from org %s (by %s)",
            request.email,
            org_id,
            caller_email,
        )
        return {"status": "success", "message": "Member removed successfully"}
    except Exception as exc:
        logger.error("Error removing member: %s", exc)
        return {"status": "fail", "message": f"Error removing member: {exc}"}
