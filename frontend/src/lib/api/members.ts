import { apiFetch } from "@/lib/api/http";
import type { LoginResponse, MemberListResponse } from "@/lib/api-types";

/** Accept an invitation (token from the invite link). Returns a JWT. */
export async function joinOrganisation(
  email: string,
  password: string,
  inviteToken: string,
  name?: string,
): Promise<LoginResponse> {
  return apiFetch<LoginResponse>(
    "/members/join",
    {
      method: "POST",
      body: JSON.stringify({
        email,
        password,
        invite_token: inviteToken,
        ...(name ? { name } : {}),
      }),
    },
    false,
  );
}

export interface Invitation {
  invite_id: string;
  email: string;
  role: string;
  role_label: string;
  created_by?: string | null;
  created_at?: string | null;
  expires_at?: string | null;
  email_sent: boolean;
}

export interface CreatedInvitation extends Invitation {
  /** One-time link, only when email isn't set up (it's emailed otherwise); shown once. */
  invite_url: string | null;
  /** Why the link has to be shared by hand. */
  email_note?: string | null;
}

export interface InvitationLookup extends Invitation {
  org_id: string;
  org_name: string;
  /** The invited email already has a VoicEra account (join with its password). */
  account_exists: boolean;
}

/** Invite someone. With email set up the API emails the link and never returns it. */
export async function createInvitation(email: string, role: string): Promise<CreatedInvitation> {
  return apiFetch<CreatedInvitation>("/members/invitations", {
    method: "POST",
    body: JSON.stringify({ email, role }),
  });
}

export async function listInvitations(): Promise<Invitation[]> {
  return apiFetch<Invitation[]>("/members/invitations");
}

export async function revokeInvitation(inviteId: string): Promise<{ status: string }> {
  return apiFetch(`/members/invitations/${encodeURIComponent(inviteId)}`, { method: "DELETE" });
}

/** Public: what the join page shows for an invite link. */
export async function lookupInvitation(token: string): Promise<InvitationLookup> {
  return apiFetch<InvitationLookup>(
    "/members/invitations/lookup",
    { method: "POST", body: JSON.stringify({ token }) },
    false,
  );
}

export async function listMembers(orgId: string): Promise<MemberListResponse> {
  return apiFetch<MemberListResponse>(`/members/${encodeURIComponent(orgId)}`);
}

/** Promote a member to admin in the caller's active org (super_admin only). */
export async function assignAdmin(email: string): Promise<{ status: string }> {
  return apiFetch("/members/assign-admin", {
    method: "POST",
    body: JSON.stringify({ email }),
  });
}

/** Remove a member from the caller's active org (super_admin only). */
export async function removeMember(email: string): Promise<{ status: string }> {
  return apiFetch("/members/remove", {
    method: "POST",
    body: JSON.stringify({ email }),
  });
}
