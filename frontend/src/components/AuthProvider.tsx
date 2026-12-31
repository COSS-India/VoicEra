"use client";

import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { useRouter } from "next/navigation";
import { SessionTimeoutGuard } from "@/components/auth/SessionTimeoutGuard";
import { ApiError, getMe } from "@/lib/api-client";
import { clearSession, getSession, saveSession, type AuthSession } from "@/lib/auth-storage";
import { getLastActivityAt, markSessionExpiredForLogin, shouldExpire } from "@/lib/session-timeout";

interface AuthContextValue {
  session: AuthSession | null;
  loading: boolean;
  signOut: () => void;
}

const AuthContext = createContext<AuthContextValue>({
  session: null,
  loading: true,
  signOut: () => {},
});

export function AuthProvider({ children }: { children: ReactNode }) {
  const router = useRouter();
  const [session, setSession] = useState<AuthSession | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const stored = getSession();
    if (!stored) {
      setLoading(false);
      router.replace("/");
      return;
    }

    if (stored.mustChangePassword) {
      router.replace("/set-password");
      return;
    }

    // Reopening after the inactivity + grace window must not revive the session.
    const last = getLastActivityAt();
    if (last && shouldExpire(last)) {
      clearSession();
      markSessionExpiredForLogin();
      setLoading(false);
      router.replace("/");
      return;
    }

    getMe()
      .then((me) => {
        const orgName =
          me.organisation_name ??
          me.organisations?.find((o) => o.org_id === stored.orgId)?.name;
        const merged: AuthSession = {
          ...stored,
          ...(orgName ? { orgName } : {}),
          // Prefer the profile `name` field from /users/me — never derive from email.
          name: me.name?.trim() || stored.name?.trim() || undefined,
        };
        saveSession(merged);
        setSession(merged);
      })
      .catch((err) => {
        // The API client is already opening /set-password; keep the session for it.
        if (err instanceof ApiError && err.code === "password_change_required") return;
        clearSession();
        router.replace("/");
      })
      .finally(() => setLoading(false));
  }, [router]);

  function signOut() {
    clearSession();
    setSession(null);
    router.replace("/");
  }

  if (loading) {
    return (
      <div className="flex min-h-[50vh] items-center justify-center text-sm text-v-muted">
        Loading workspace…
      </div>
    );
  }

  if (!session) return null;

  return (
    <AuthContext.Provider value={{ session, loading, signOut }}>
      <SessionTimeoutGuard />
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  return useContext(AuthContext);
}
