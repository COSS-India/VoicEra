"""Member API routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool

from app.auth import get_current_user
from app.database_init import ROLE_SUPER_ADMIN
from app.models.schemas import (
    MemberRoleUpdate,
    AssignAdminRequest,
    InvitationCreate,
    InvitationLookupRequest,
    MemberJoin,
    RemoveMemberRequest,
    UserLoginResponse,
)
from app import rbac
from app.services import audit_log, invitation_service, mail, member_service, org_service
from app.services.mail import templates
from app.services.secure import security_audit
from app.services import user_service

router = APIRouter(prefix="/members", tags=["members"])


def _client_ip(request: Request) -> str | None:
    from app.routers.try_agent import _client_ip as client_ip

    return client_ip(request)


def _require_active_org(current_user: dict[str, Any]) -> str:
    org_id = current_user.get("org_id")
    if not org_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No active organisation in token",
        )
    return org_id


@router.post(
    "/join",
    response_model=UserLoginResponse,
    status_code=status.HTTP_201_CREATED,
)
async def join_organisation(body: MemberJoin, request: Request) -> dict[str, Any]:
    """Accept an invitation (token from the invite link) and sign in."""
    invitation = invitation_service.find_valid(body.invite_token or "")
    if not invitation:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "This invitation link isn't valid any more (used, expired or withdrawn). "
                "Ask your organisation's Super admin or an Admin to invite you again."
            ),
        )
    if str(body.email) != str(invitation["email"]).lower():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This invitation was sent to a different email address. Use the email it was sent to.",
        )
    result = member_service.join_organisation(
        body.email,
        body.password,
        invitation["org_id"],
        invitation["role"],
        name=body.name,
        ip=_client_ip(request),
        # Only an emailed link proves the address; a shared one was seen by the inviter.
        email_proven=bool(invitation.get("email_only")),
    )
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
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=result["message"],
        )
    invitation_service.mark_accepted(invitation["invite_id"], result["email"])
    audit_log.record(
        result["org_id"],
        entity_type="member",
        action="joined",
        actor_email=result["email"],
        actor_role=result["role"],
        entity_id=result["email"],
        entity_name=result["email"],
        detail=f"role={result['role']} invite={invitation['invite_id']}",
    )
    return user_service.auth_response_for_membership(
        result["email"],
        result["org_id"],
        result["role"],
        message=result["message"],
        is_first_login=result.get("is_first_login", False),
    )


@router.post("/invitations", status_code=status.HTTP_201_CREATED)
async def create_invitation(
    body: InvitationCreate,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Invite a person with a role.

    With email set up, the invitation is always emailed and the link is never
    returned, so opening it proves the person owns that inbox. Without email,
    the link is returned for the inviter to share, and joining with it doesn't
    count as proof of the address.
    """
    org_id = _require_active_org(current_user)
    caller_email = str(current_user["email"])
    caller_role = rbac.membership_role(caller_email, org_id) or str(current_user.get("role") or "")
    try:
        invitation, token = invitation_service.create_invitation(
            org_id, email=str(body.email), role=body.role, caller_email=caller_email, caller_role=caller_role
        )
    except invitation_service.InvitationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    url = invitation_service.invite_url(token)
    email_sent = mail.is_configured()
    if email_sent:
        org = org_service.get_organisation(org_id) or {}
        inviter = (user_service.find_user(caller_email) or {}).get("name") or caller_email
        message = templates.invitation_email(
            str(body.email),
            inviter=str(inviter),
            org_name=str(org.get("name") or org_id),
            role_label=invitation["role_label"],
            url=url,
            expires_days=invitation_service.INVITE_TTL.days,
        )
        if not await run_in_threadpool(mail.send, message):
            invitation_service.revoke(org_id, invitation["invite_id"])
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="We couldn't send the invitation just now. Try again in a minute.",
            )
        invitation_service.mark_email_sent(invitation["invite_id"])
    audit_log.record(
        org_id,
        entity_type="member",
        action="invited",
        actor_email=caller_email,
        actor_role=caller_role,
        entity_id=str(body.email),
        entity_name=str(body.email),
        detail=f"role={body.role} email_sent={email_sent}",
    )
    if email_sent:
        return {**invitation, "email_sent": True, "email_note": None, "invite_url": None}
    return {
        **invitation,
        "email_sent": False,
        "email_note": "email isn't set up on this VoicEra",
        "invite_url": url,
    }


@router.get("/invitations")
async def list_invitations(current_user: dict[str, Any] = Depends(get_current_user)) -> list[dict[str, Any]]:
    """Pending invitations (links are not shown again)."""
    return invitation_service.list_pending(_require_active_org(current_user))


@router.delete("/invitations/{invite_id}")
async def revoke_invitation(invite_id: str, current_user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    org_id = _require_active_org(current_user)
    if not invitation_service.revoke(org_id, invite_id):
        raise HTTPException(status_code=404, detail="Invitation not found")
    audit_log.record(
        org_id,
        entity_type="member",
        action="invitation_revoked",
        actor_email=str(current_user["email"]),
        actor_role=str(current_user.get("role") or ""),
        entity_id=invite_id,
        entity_name=invite_id,
    )
    return {"status": "success", "message": "Invitation withdrawn"}


@router.post("/invitations/lookup")
async def lookup_invitation(body: InvitationLookupRequest) -> dict[str, Any]:
    """Public: what the join page shows for an invite link."""
    found = invitation_service.lookup(body.token)
    if not found:
        raise HTTPException(
            status_code=404,
            detail="This invitation link isn't valid any more (used, expired or withdrawn).",
        )
    return found


@router.get("/{org_id}", response_model=dict[str, Any])
async def get_members(
    org_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """List members for an organisation (Bearer; must be a member of that org)."""
    membership = member_service.get_membership(current_user["email"], org_id)
    if not membership:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to access members of this organization",
        )

    result = member_service.get_members_by_org(org_id)
    if result["status"] == "fail":
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=result["message"],
        )
    return result


@router.post("/assign-admin", response_model=dict[str, Any])
async def assign_admin(
    body: AssignAdminRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Promote a member to admin (super_admin only; active org from JWT)."""
    org_id = _require_active_org(current_user)
    if current_user.get("role") != ROLE_SUPER_ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only super admins can assign admins",
        )

    result = member_service.assign_admin(
        body,
        current_user["email"],
        org_id,
        current_user.get("role") or "",
    )
    if result["status"] == "fail":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=result["message"],
        )
    audit_log.record(
        org_id,
        entity_type="member",
        action="role_changed",
        actor_email=str(current_user["email"]),
        actor_role=str(current_user.get("role") or ""),
        entity_id=body.email,
        entity_name=body.email,
        detail="promoted to admin",
    )
    return result


@router.patch("/role", response_model=dict[str, Any])
async def change_member_role(
    body: MemberRoleUpdate,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Change a member's role (Super admin: any role but Super admin; Admin: Campaign manager or Viewer)."""
    org_id = _require_active_org(current_user)
    caller_role = rbac.membership_role(str(current_user["email"]), org_id) or str(current_user.get("role") or "")
    result = member_service.set_role(
        str(body.email),
        body.role,
        caller_email=str(current_user["email"]),
        caller_role=caller_role,
        org_id=org_id,
    )
    if result["status"] == "fail":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=result["message"])
    if result.get("previous_role") != result.get("role"):
        audit_log.record(
            org_id,
            entity_type="member",
            action="role_changed",
            actor_email=str(current_user["email"]),
            actor_role=caller_role,
            entity_id=str(body.email),
            entity_name=str(body.email),
            detail=f"{result.get('previous_role')} -> {result.get('role')}",
        )
        security_audit.record(
            "config.change",
            org_id=org_id,
            actor_type="user",
            actor_id=str(current_user["email"]),
            actor_role=caller_role,
            outcome="success",
            action="role_changed",
            metadata={"member": str(body.email), "from": result.get("previous_role"), "to": result.get("role")},
        )
    return result


@router.post("/remove", response_model=dict[str, Any])
async def remove_member(
    body: RemoveMemberRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Remove a member (Super admin: anyone but themselves; Admin: Campaign managers and Viewers)."""
    org_id = _require_active_org(current_user)
    caller_role = rbac.membership_role(str(current_user["email"]), org_id) or str(current_user.get("role") or "")
    result = member_service.remove_member(
        body,
        current_user["email"],
        org_id,
        caller_role,
    )
    if result["status"] == "fail":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=result["message"],
        )
    audit_log.record(
        org_id,
        entity_type="member",
        action="removed",
        actor_email=str(current_user["email"]),
        actor_role=str(current_user.get("role") or ""),
        entity_id=body.email,
        entity_name=body.email,
    )
    return result
