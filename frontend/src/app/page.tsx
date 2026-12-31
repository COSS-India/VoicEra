"use client";

import { useCallback, useEffect, useState } from "react";
// Launchpad: self-signup disabled — accounts are provisioned by operators.
// import Link from "next/link";
import { useRouter } from "next/navigation";
import { AnimatePresence, motion } from "framer-motion";
import { AuthHero } from "@/components/auth/AuthHero";
import { PasswordInput } from "@/components/ui/Field";
import { NoticeToast } from "@/components/ui/NoticeToast";
import { Spinner } from "@/components/ui/Spinner";
import { ApiError, login } from "@/lib/api-client";
import { takeNotice } from "@/lib/auth-notice";
import { saveSession } from "@/lib/auth-storage";
import { consumeSessionExpiredFlag } from "@/lib/session-timeout";
import { markWalkthroughPending } from "@/components/walkthrough";

/** Same words as the API's answer to a wrong password. */
const WRONG_LOGIN =
  "That email and password don't match. Forgot your password? Contact your program manager.";

export default function SignInPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [signingIn, setSigningIn] = useState(false);
  const [error, setError] = useState("");
  const [sessionExpired, setSessionExpired] = useState(() =>
    typeof window !== "undefined" ? consumeSessionExpiredFlag() : false,
  );

  const [passwordReset, setPasswordReset] = useState(false);
  const closeReset = useCallback(() => setPasswordReset(false), []);

  useEffect(() => {
    const notice = takeNotice("password_reset", "setup_ended");
    if (notice === "password_reset") setPasswordReset(true);
    if (notice === "setup_ended") {
      setError("Your session ended. Sign in again with your temporary password.");
    }
  }, []);

  async function submit() {
    if (!email.trim() || !password) {
      setError("Enter your email and password.");
      return;
    }
    setSigningIn(true);
    setError("");
    setSessionExpired(false);
    try {
      const data = await login(email.trim(), password);
      if (data.status === "fail" || !data.access_token) {
        setError(data.message ?? "Invalid email or password.");
        setSigningIn(false);
        return;
      }
      saveSession({
        accessToken: data.access_token,
        email: email.trim(),
        name: data.name?.trim() || undefined,
        orgId: data.org_id,
        role: data.role,
        mustChangePassword: data.must_change_password,
      });
      if (data.must_change_password) {
        router.push("/set-password");
        return;
      }
      if (data.is_first_login) markWalkthroughPending();
      router.push("/dashboard");
    } catch (err) {
      if (err instanceof ApiError) {
        // 422: not a valid email address, so there is no such account either.
        setError(err.status === 422 ? WRONG_LOGIN : err.message);
      } else {
        setError("Couldn't reach the server. Try again.");
      }
      setSigningIn(false);
    }
  }

  return (
    <main className="grid min-h-screen w-full grid-cols-1 lg:grid-cols-[1.04fr_1fr]">
      <AuthHero />

      <div className="flex flex-col justify-center px-6 py-10 sm:px-12 sm:py-12">
        <motion.div
          initial={{ opacity: 0, y: 14 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.45, ease: [0.4, 0, 0.2, 1] }}
          className="mx-auto flex w-full max-w-sm flex-col gap-6"
        >
          <div className="flex flex-col gap-2">
            <h2 className="m-0 text-3xl font-semibold tracking-tight">
              {sessionExpired ? "Session Expired" : "Sign in"}
            </h2>
            <p className="m-0 text-sm font-light leading-relaxed text-v-muted">
              {sessionExpired
                ? "Your session has expired due to inactivity. Please log in again to continue."
                : "Welcome back — sign in to your VoicEra workspace."}
            </p>
          </div>

          <form
            noValidate
            className="flex flex-col gap-4"
            onSubmit={(e) => {
              e.preventDefault();
              submit();
            }}
          >
            <div className="flex flex-col gap-2.5">
              <label htmlFor="email" className="text-[13px] font-medium">
                Email
              </label>
              <input
                id="email"
                type="email"
                autoComplete="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@organisation.org"
                className="w-full box-border rounded-v-sm border border-v-line-strong bg-blue px-3.5 py-3.5 text-[15.5px] text-v-fg focus:border-v-accent"
              />
            </div>

            <div className="flex flex-col gap-2.5">
              <label htmlFor="password" className="text-[13px] font-medium">
                Password
              </label>
              <PasswordInput
                id="password"
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="••••••••"
                aria-invalid={Boolean(error)}
                className={`w-full box-border rounded-v-sm border bg-white px-3.5 py-3.5 text-[15.5px] text-v-fg focus:border-v-accent ${error ? "border-v-danger" : "border-v-line-strong"}`}
              />
            </div>

            <AnimatePresence>
              {error ? (
                <motion.span
                  role="alert"
                  initial={{ opacity: 0, y: -4 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0 }}
                  transition={{ duration: 0.2 }}
                  className="text-[12.5px] text-v-danger"
                >
                  {error}
                </motion.span>
              ) : null}
            </AnimatePresence>

            <button
              type="submit"
              disabled={signingIn}
              className="mt-0.5 flex w-full cursor-pointer items-center justify-center gap-2.5 rounded-v-sm bg-v-fg px-4.5 py-3.5 text-[15px] font-semibold text-white transition-colors hover:bg-v-accent disabled:cursor-not-allowed disabled:opacity-50"
            >
              {signingIn ? <Spinner /> : null}
              {signingIn ? "Signing in" : sessionExpired ? "Log In" : "Sign in"}
            </button>
          </form>

          {/* Launchpad: self-signup disabled — accounts are provisioned by operators.
          <p className="text-center text-xs text-v-muted">
            Don&rsquo;t have an account?{" "}
            <Link href="/signup" className="font-medium text-v-accent hover:text-v-accent-deep">
              Sign up
            </Link>
          </p>
          */}
        </motion.div>
      </div>
      {passwordReset ? (
        <NoticeToast
          tone="info"
          message="Your password was reset. Sign in with the temporary password you were given."
          onClose={closeReset}
        />
      ) : null}
    </main>
  );
}
