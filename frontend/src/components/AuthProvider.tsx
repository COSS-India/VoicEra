"use client";

import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { useRouter } from "next/navigation";
import { SessionTimeoutGuard } from "@/components/auth/SessionTimeoutGuard";
import { getMe } from "@/lib/api-client";
import { clearSession, getSession, isDemoToken, saveSession, type AuthSession } from "@/lib/auth-storage";
import { getLastActivityAt, markSessionExpiredForLogin, shouldExpire } from "@/lib/session-timeout";
import { BrandPreloader } from "@/components/ui/BrandPreloader";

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
      router.replace("/signin");
      return;
    }

    // Reopening after the inactivity + grace window must not revive the session.
    const last = getLastActivityAt();
    if (last && shouldExpire(last)) {
      clearSession();
      markSessionExpiredForLogin();
      setLoading(false);
      router.replace("/signin");
      return;
    }

    if (isDemoToken(stored.accessToken)) {
      setSession(stored);
      setLoading(false);
      return;
    }

    getMe()
      .then((me) => {
        const orgName =
          me.organisation_name ??
          me.organisations?.find((o) => o.org_id === stored.orgId)?.name;
        const merged: AuthSession = {
          ...stored,
          // The account's stored form (punycode domain), which may differ from what was typed.
          email: me.email || stored.email,
          ...(orgName ? { orgName } : {}),
          // Prefer the profile `name` field from /users/me — never derive from email.
          name: me.name?.trim() || stored.name?.trim() || undefined,
        };
        saveSession(merged);
        setSession(merged);
      })
      .catch(() => {
        clearSession();
        router.replace("/signin");
      })
      .finally(() => setLoading(false));
  }, [router]);

  function signOut() {
    clearSession();
    setSession(null);
    router.replace("/signin");
  }

  if (loading) {
    return <BrandPreloader />;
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
