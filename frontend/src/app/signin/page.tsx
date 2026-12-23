"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { AnimatePresence, motion } from "framer-motion";
import { AuthFooter } from "@/components/auth/AuthFooter";
import { AuthHero } from "@/components/auth/AuthHero";
import { CODE_LENGTH, CodeInput } from "@/components/auth/CodeInput";
import { DemoAgentNote } from "@/components/auth/DemoAgentNote";
import { ResendCode } from "@/components/auth/ResendCode";
import { PasswordInput } from "@/components/ui/Field";
import { Spinner } from "@/components/ui/Spinner";
import { ApiError, login } from "@/lib/api-client";
import { getAuthOptions, requestSignInCode, verifySignInCode } from "@/lib/api/users";
import type { LoginResponse } from "@/lib/api-types";
import { DEMO_TOKEN, saveSession } from "@/lib/auth-storage";
import { errorMessage } from "@/lib/error-message";
import { landingAfterAuth } from "@/lib/first-run";
import { saveResetEmail } from "@/lib/reset-email";
import { consumeSessionExpiredFlag } from "@/lib/session-timeout";

const inputClass =
  "w-full box-border rounded-v-sm border border-v-line-strong bg-white px-3.5 py-3.5 text-[15.5px] text-v-fg focus:border-v-accent";
const primaryButtonClass =
  "mt-0.5 flex w-full cursor-pointer items-center justify-center gap-2.5 rounded-v-sm bg-v-fg px-4.5 py-3.5 text-[15px] font-semibold text-white transition-colors hover:bg-v-accent disabled:cursor-not-allowed disabled:opacity-50";
const linkButtonClass = "cursor-pointer font-medium text-v-accent hover:text-v-accent-deep disabled:opacity-50";

export default function SignInPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [signingIn, setSigningIn] = useState(false);
  const [error, setError] = useState("");
  const [sessionExpired, setSessionExpired] = useState(() =>
    typeof window !== "undefined" ? consumeSessionExpiredFlag() : false,
  );
  // Email features only show once the server says email is set up.
  const [emailEnabled, setEmailEnabled] = useState(false);
  // S2: the address a code was sent to, while the code screen is shown.
  const [codeEmail, setCodeEmail] = useState<string | null>(null);
  const [code, setCode] = useState("");
  const [codeInvalid, setCodeInvalid] = useState(false);
  const [resendAt, setResendAt] = useState(0);
  const [sendingCode, setSendingCode] = useState(false);

  useEffect(() => {
    let cancelled = false;
    getAuthOptions()
      .then((options) => {
        if (!cancelled) setEmailEnabled(options.email_enabled);
      })
      .catch(() => {
        /* email features stay hidden */
      });
    return () => {
      cancelled = true;
    };
  }, []);

  function finishSignIn(data: LoginResponse, signedInEmail: string) {
    saveSession({
      accessToken: data.access_token,
      email: signedInEmail.trim().toLowerCase(),
      name: data.name?.trim() || undefined,
      orgId: data.org_id,
      role: data.role,
    });
    router.push(landingAfterAuth(data.is_first_login));
  }

  async function submit() {
    if (!email || !password) return;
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
      finishSignIn(data, email);
    } catch (err) {
      setError(errorMessage(err, "Couldn't reach the server. Try again."));
      setSigningIn(false);
    }
  }

  async function sendCode() {
    const target = email.trim();
    if (!target) {
      setError("Enter your email first.");
      return;
    }
    setSendingCode(true);
    setError("");
    setSessionExpired(false);
    try {
      const sent = await requestSignInCode(target);
      setCodeEmail(target.toLowerCase());
      setCode("");
      setCodeInvalid(false);
      setResendAt(Date.now() + sent.resend_after * 1000);
    } catch (err) {
      const retryAfter = err instanceof ApiError ? Number(err.data?.retry_after) : NaN;
      if (err instanceof ApiError && err.code === "resend_too_soon" && Number.isFinite(retryAfter)) {
        // The code sent moments ago still works: show its screen with the wait.
        setResendAt(Date.now() + retryAfter * 1000);
        setCodeEmail(target.toLowerCase());
        setCode("");
        setCodeInvalid(false);
      } else if (err instanceof ApiError && err.code === "too_many_requests" && Number.isFinite(retryAfter)) {
        setResendAt(Date.now() + retryAfter * 1000); // no resend link until the limit resets
      }
      setError(errorMessage(err, "We couldn't send the email just now. Try again, or sign in with your password."));
    } finally {
      setSendingCode(false);
    }
  }

  async function verify(digits: string) {
    if (!codeEmail || digits.length !== CODE_LENGTH || signingIn) return;
    setSigningIn(true);
    setError("");
    try {
      finishSignIn(await verifySignInCode(codeEmail, digits), codeEmail);
    } catch (err) {
      setCodeInvalid(err instanceof ApiError && (err.code === "wrong_code" || err.code === "code_expired"));
      setError(errorMessage(err, "Couldn't reach the server. Try again."));
      setSigningIn(false);
    }
  }

  function leaveCodeScreen(keepEmail: boolean) {
    setCodeEmail(null);
    setCode("");
    setError("");
    if (!keepEmail) setEmail("");
  }

  function forgotPassword() {
    saveResetEmail(email);
    router.push("/forgot-password");
  }

  // Dev-only: lets the UI be explored when no backend is running. The demo
  // token is never sent to any server (see lib/api/http.ts).
  function enterDemo() {
    saveSession({
      accessToken: DEMO_TOKEN,
      email: "demo@localhost",
      orgId: "demo",
      orgName: "Demo workspace (local)",
      role: "admin",
    });
    router.push("/agent-builder");
  }

  const errorLine = (
    <AnimatePresence>
      {error ? (
        <motion.span
          id="signin-error"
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
  );

  return (
    <main className="grid min-h-dvh w-full grid-cols-1 grid-rows-[auto_1fr_auto] lg:grid-cols-[1.04fr_1fr] lg:grid-rows-none">
      <AuthHero />

      <div className="flex flex-col justify-center px-6 py-10 sm:px-12 sm:py-12">
        <motion.div
          initial={{ opacity: 0, y: 14 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.45, ease: [0.4, 0, 0.2, 1] }}
          className="mx-auto flex w-full max-w-sm flex-col gap-6"
        >
          {codeEmail ? (
            <>
              <div className="flex flex-col gap-2">
                <h2 className="m-0 text-3xl font-semibold tracking-tight">Check your email</h2>
                <p id="code-hint" className="m-0 text-sm font-light leading-relaxed text-v-muted">
                  We sent a 6-digit code to <span className="font-medium text-v-fg">{codeEmail}</span>. It expires in
                  10 minutes.
                </p>
              </div>

              <form
                className="flex flex-col gap-4"
                onSubmit={(e) => {
                  e.preventDefault();
                  void verify(code);
                }}
              >
                <CodeInput
                  label="Sign-in code"
                  value={code}
                  onChange={(digits) => {
                    setCode(digits);
                    setCodeInvalid(false);
                  }}
                  onComplete={(digits) => void verify(digits)}
                  invalid={codeInvalid}
                  describedBy={error ? "code-hint signin-error" : "code-hint"}
                  disabled={signingIn}
                  autoFocus
                />
                {errorLine}
                <button type="submit" disabled={code.length !== CODE_LENGTH || signingIn} className={primaryButtonClass}>
                  {signingIn ? <Spinner /> : null}
                  {signingIn ? "Signing in" : "Sign in"}
                </button>
              </form>

              <ResendCode availableAt={resendAt} onResend={() => void sendCode()} busy={sendingCode || signingIn} />
              <p className="m-0 text-center text-xs text-v-muted">
                <button
                  type="button"
                  onClick={() => leaveCodeScreen(true)}
                  disabled={sendingCode || signingIn}
                  className={linkButtonClass}
                >
                  Sign in with a password instead
                </button>
                {" · "}
                <button
                  type="button"
                  onClick={() => leaveCodeScreen(false)}
                  disabled={sendingCode || signingIn}
                  className={linkButtonClass}
                >
                  Use a different email
                </button>
              </p>
              <p className="m-0 text-center text-xs text-v-muted">
                New to VoicEra?{" "}
                <Link href="/signup" className="font-medium text-v-accent hover:text-v-accent-deep">
                  Sign up
                </Link>
              </p>
            </>
          ) : (
            <>
              <div className="flex flex-col gap-2">
                <h2 className="m-0 text-3xl font-semibold tracking-tight">
                  {sessionExpired ? "Session Expired" : "Sign in"}
                </h2>
                <p className="m-0 text-sm font-light leading-relaxed text-v-muted">
                  {sessionExpired
                    ? "Your session has expired due to inactivity. Please log in again to continue."
                    : "Welcome back. Sign in to your VoicEra sandbox."}
                </p>
              </div>
              <DemoAgentNote mode="signin" />

              <form
                className="flex flex-col gap-4"
                onSubmit={(e) => {
                  e.preventDefault();
                  void submit();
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
                  <div className="flex items-center justify-between">
                    <label htmlFor="password" className="text-[13px] font-medium">
                      Password
                    </label>
                    {emailEnabled ? (
                      <button type="button" onClick={forgotPassword} className={`text-[12.5px] ${linkButtonClass}`}>
                        Forgot password?
                      </button>
                    ) : null}
                  </div>
                  <PasswordInput
                    id="password"
                    autoComplete="current-password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="••••••••"
                    className={inputClass}
                  />
                </div>

                {errorLine}

                <button type="submit" disabled={!email || !password || signingIn} className={primaryButtonClass}>
                  {signingIn ? <Spinner /> : null}
                  {signingIn ? "Signing in" : sessionExpired ? "Log In" : "Sign in"}
                </button>
              </form>

              {emailEnabled ? (
                <>
                  <div className="flex items-center gap-3 text-xs text-v-muted" aria-hidden>
                    <span className="h-px flex-1 bg-v-line" />
                    or
                    <span className="h-px flex-1 bg-v-line" />
                  </div>
                  <button
                    type="button"
                    onClick={() => void sendCode()}
                    disabled={sendingCode}
                    className="flex w-full cursor-pointer items-center justify-center gap-2.5 rounded-v-sm border border-v-line-strong bg-transparent px-4.5 py-3.5 text-[15px] font-medium text-v-fg transition-colors hover:border-v-accent hover:text-v-accent disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    {sendingCode ? <Spinner light={false} /> : null}
                    Email me a sign-in code
                  </button>
                </>
              ) : null}

              {process.env.NODE_ENV !== "production" ? (
                <div className="flex flex-col gap-2 border-t border-v-line pt-5">
                  <button
                    type="button"
                    onClick={enterDemo}
                    className="w-full cursor-pointer rounded-v-sm border border-v-line-strong bg-transparent px-4.5 py-3 text-[14px] font-medium text-v-fg transition-colors hover:border-v-accent hover:text-v-accent"
                  >
                    Continue in demo mode
                  </button>
                  <p className="m-0 text-center text-xs text-v-muted">
                    Local only, no backend. You can browse the screens; nothing is saved and Copilot won&rsquo;t reply.
                  </p>
                </div>
              ) : null}

              <p className="text-center text-xs text-v-muted">
                Don&rsquo;t have an account?{" "}
                <Link href="/signup" className="font-medium text-v-accent hover:text-v-accent-deep">
                  Sign up
                </Link>
                {" · "}
                <Link href="/" className="font-medium text-v-accent hover:text-v-accent-deep">
                  Build an agent first
                </Link>
              </p>
            </>
          )}
        </motion.div>
      </div>
      <AuthFooter />
    </main>
  );
}
