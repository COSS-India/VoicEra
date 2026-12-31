import { clearActivityTracking, touchActivity } from "@/lib/session-timeout";

const TOKEN_KEY = "voicera_access_token";
const SESSION_KEY = "voicera_session";

export interface AuthSession {
  accessToken: string;
  email: string;
  name?: string;
  orgId: string;
  orgName?: string;
  role: string;
  /** Signed in with a temporary password: only /set-password works until it's replaced. */
  mustChangePassword?: boolean;
}

/** Admin or super admin of the active org. The API re-checks the role server-side. */
export function isOrgAdmin(session: Pick<AuthSession, "role"> | null | undefined): boolean {
  return session?.role === "admin" || session?.role === "super_admin";
}

export function getAccessToken(): string | null {
  if (typeof window === "undefined") return null;
  return localStorage.getItem(TOKEN_KEY);
}

export function getSession(): AuthSession | null {
  if (typeof window === "undefined") return null;
  const raw = localStorage.getItem(SESSION_KEY);
  if (!raw) return null;
  try {
    return JSON.parse(raw) as AuthSession;
  } catch {
    return null;
  }
}

export function saveSession(session: AuthSession) {
  localStorage.setItem(TOKEN_KEY, session.accessToken);
  localStorage.setItem(SESSION_KEY, JSON.stringify(session));
  // Fresh login / session write starts the active-session inactivity clock.
  touchActivity();
}

/** The API says a new password is needed (e.g. for an account that was already signed in). */
export function markMustChangePassword() {
  const session = getSession();
  if (session) {
    localStorage.setItem(SESSION_KEY, JSON.stringify({ ...session, mustChangePassword: true }));
  }
}

export function clearSession() {
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(SESSION_KEY);
  clearActivityTracking();
}
