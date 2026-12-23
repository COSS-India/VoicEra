"use client";

import { Suspense, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { AuthFooter } from "@/components/auth/AuthFooter";
import { AuthHero } from "@/components/auth/AuthHero";
import { PasswordRulesList } from "@/components/auth/PasswordRulesList";
import { PasswordInput } from "@/components/ui/Field";
import { Spinner } from "@/components/ui/Spinner";
import { ApiError } from "@/lib/api-client";
import { checkResetLink, resetPassword } from "@/lib/api/users";
import { saveSession } from "@/lib/auth-storage";
import { errorMessage } from "@/lib/error-message";
import { landingAfterAuth } from "@/lib/first-run";
import { PASSWORD_MAX_LENGTH, passwordRulesMet } from "@/lib/password-rules";

const inputClass =
  "w-full box-border rounded-v-sm border border-v-line-strong bg-white px-3.5 py-3.5 text-[15.5px] text-v-fg focus:border-v-accent aria-[invalid=true]:border-v-danger";
const primaryButtonClass =
  "mt-0.5 flex w-full cursor-pointer items-center justify-center gap-2.5 rounded-v-sm bg-v-fg px-4.5 py-3.5 text-[15px] font-semibold text-white transition-colors hover:bg-v-accent disabled:cursor-not-allowed disabled:opacity-50";
const secondaryButtonClass =
  "flex w-full items-center justify-center rounded-v-sm border border-v-line-strong px-4.5 py-3.5 text-[15px] font-medium text-v-fg transition-colors hover:border-v-accent hover:text-v-accent";

const EXPIRED_MESSAGE = "This link has expired. Reset links work once and last 1 hour.";

type Phase = "checking" | "unreachable" | "missing" | "expired" | "ready" | "done";

export default function ResetPasswordPage() {
  return (
    <Suspense
      fallback={
        <main className="flex min-h-screen w-full items-center justify-center">
          <Spinner />
        </main>
      }
    >
      <ResetPasswordInner />
    </Suspense>
  );
}

/** S9: choose a new password from an emailed link, then land signed in. */
function ResetPasswordInner() {
  const router = useRouter();
  const searchParams = useSearchParams();
  // Read once: the token is stripped from the address bar right after.
  const [token] = useState(() => searchParams.get("token") ?? "");
  // No token: opened without the emailed link, or refreshed after it was stripped.
  const [phase, setPhase] = useState<Phase>(token ? "checking" : "missing");
  const [checkAttempt, setCheckAttempt] = useState(0);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [doneMessage, setDoneMessage] = useState("");
  // The rules turn red once the field is left or Save is pressed.
  const [attempted, setAttempted] = useState(false);
  const [passwordLeft, setPasswordLeft] = useState(false);

  // Keep the token out of history, bookmarks and screenshots.
  useEffect(() => {
    if (window.location.search) window.history.replaceState(null, "", "/reset-password");
  }, []);

  useEffect(() => {
    if (!token) return;
    let cancelled = false;
    checkResetLink(token)
      .then((link) => {
        if (cancelled) return;
        setEmail(link.email);
        setPhase("ready");
      })
      .catch((err) => {
        if (cancelled) return;
        // Any refusal (expired, or a link mangled into an invalid token) needs a new link;
        // only network trouble, rate limits and server errors are worth retrying.
        const refused = err instanceof ApiError && err.status < 500 && err.status !== 429;
        setPhase(refused ? "expired" : "unreachable");
      });
    return () => {
      cancelled = true;
    };
  }, [token, checkAttempt]);

  const mismatch = confirm.length > 0 && confirm !== password;
  const canSave = passwordRulesMet(password) && confirm === password && !saving;
  const passwordInvalid = (attempted || passwordLeft) && !passwordRulesMet(password);
  const confirmError = mismatch ? "Passwords don't match." : attempted && !confirm ? "Type your new password again." : "";

  async function save() {
    if (saving) return;
    if (!canSave) {
      setAttempted(true);
      document.getElementById(passwordRulesMet(password) ? "confirm-password" : "new-password")?.focus();
      return;
    }
    setSaving(true);
    setError("");
    try {
      const data = await resetPassword(token, password);
      if (data.access_token) {
        saveSession({
          accessToken: data.access_token,
          email,
          name: data.name?.trim() || undefined,
          orgId: data.org_id,
          role: data.role,
        });
        // Stay busy while navigating: the link is used up, so a second click would fail.
        router.push(landingAfterAuth(data.is_first_login));
        return;
      }
      setDoneMessage(data.message);
      setPhase("done");
      setSaving(false);
    } catch (err) {
      if (err instanceof ApiError && err.code === "link_expired") {
        setPhase("expired");
      } else {
        setError(errorMessage(err, "Couldn't save your password. Try again."));
      }
      setSaving(false);
    }
  }

  let content: React.ReactNode;
  if (phase === "checking") {
    content = (
      <div className="flex justify-center py-6">
        <Spinner />
      </div>
    );
  } else if (phase === "unreachable") {
    content = (
      <>
        <div className="flex flex-col gap-2">
          <h2 className="m-0 text-3xl font-semibold tracking-tight">Couldn&apos;t check your link</h2>
          <p className="m-0 text-sm font-light leading-relaxed text-v-muted">
            We couldn&apos;t reach the server. Check your connection and try again.
          </p>
        </div>
        <button
          type="button"
          onClick={() => {
            setPhase("checking");
            setCheckAttempt((n) => n + 1);
          }}
          className={primaryButtonClass}
        >
          Try again
        </button>
      </>
    );
  } else if (phase === "missing") {
    content = (
      <>
        <div className="flex flex-col gap-2">
          <h2 className="m-0 text-3xl font-semibold tracking-tight">Open the link from your email</h2>
          <p className="m-0 text-sm font-light leading-relaxed text-v-muted">
            This page works only from the reset link we emailed you. Open that link again, or send a new one.
          </p>
        </div>
        <Link href="/forgot-password" className={secondaryButtonClass}>
          Send a new link
        </Link>
      </>
    );
  } else if (phase === "expired") {
    content = (
      <>
        <div className="flex flex-col gap-2">
          <h2 className="m-0 text-3xl font-semibold tracking-tight">Link expired</h2>
          <p className="m-0 text-sm font-light leading-relaxed text-v-muted">{EXPIRED_MESSAGE}</p>
        </div>
        <Link href="/forgot-password" className={secondaryButtonClass}>
          Send a new link
        </Link>
      </>
    );
  } else if (phase === "done") {
    content = (
      <>
        <div className="flex flex-col gap-2">
          <h2 className="m-0 text-3xl font-semibold tracking-tight">Password saved</h2>
          <p className="m-0 text-sm font-light leading-relaxed text-v-muted">{doneMessage}</p>
        </div>
        <Link href="/signin" className={secondaryButtonClass}>
          Go to sign in
        </Link>
      </>
    );
  } else {
    content = (
      <>
        <div className="flex flex-col gap-2">
          <h2 className="m-0 text-3xl font-semibold tracking-tight">Choose a new password</h2>
          <p className="m-0 text-sm font-light leading-relaxed text-v-muted">
            For <span className="font-medium text-v-fg">{email}</span>. This link works once and expires in 1 hour.
          </p>
        </div>
        <form
          className="flex flex-col gap-4"
          onSubmit={(e) => {
            e.preventDefault();
            void save();
          }}
        >
          {/* Lets password managers save the new password against the right account. */}
          <input type="email" name="username" autoComplete="username" value={email} readOnly hidden />
          <div className="flex flex-col gap-2.5">
            <label htmlFor="new-password" className="text-[13px] font-medium">
              New password
            </label>
            <PasswordInput
              id="new-password"
              autoComplete="new-password"
              maxLength={PASSWORD_MAX_LENGTH}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              onBlur={() => setPasswordLeft(password.length > 0)}
              aria-invalid={passwordInvalid || undefined}
              aria-describedby="new-password-rules"
              className={inputClass}
              autoFocus
            />
            <PasswordRulesList id="new-password-rules" password={password} showErrors={passwordInvalid} />
          </div>
          <div className="flex flex-col gap-2.5">
            <label htmlFor="confirm-password" className="text-[13px] font-medium">
              Confirm new password
            </label>
            <PasswordInput
              id="confirm-password"
              autoComplete="new-password"
              maxLength={PASSWORD_MAX_LENGTH}
              value={confirm}
              onChange={(e) => setConfirm(e.target.value)}
              aria-invalid={Boolean(confirmError) || undefined}
              aria-describedby={confirmError ? "confirm-mismatch" : undefined}
              className={inputClass}
            />
            {confirmError ? (
              <span id="confirm-mismatch" className="text-[12.5px] text-v-danger">
                {confirmError}
              </span>
            ) : null}
          </div>
          {error ? (
            <span role="alert" className="text-[12.5px] text-v-danger">
              {error}
            </span>
          ) : null}
          <button type="submit" disabled={saving} className={primaryButtonClass}>
            {saving ? <Spinner /> : null}
            Save and sign in
          </button>
        </form>
      </>
    );
  }

  return (
    <main className="grid min-h-dvh w-full grid-cols-1 grid-rows-[auto_1fr_auto] lg:grid-cols-[1.04fr_1fr] lg:grid-rows-none">
      <AuthHero />

      <div className="flex flex-col justify-center px-6 py-10 sm:px-12 sm:py-12">
        <div className="mx-auto flex w-full max-w-sm flex-col gap-6">
          {content}
          {phase !== "done" ? (
            <Link href="/signin" className="text-center text-xs font-medium text-v-accent hover:text-v-accent-deep">
              ← Back to sign in
            </Link>
          ) : null}
        </div>
      </div>
      <AuthFooter />
    </main>
  );
}
