"use client";

import { useState, useSyncExternalStore } from "react";
import Link from "next/link";
import { AuthFooter } from "@/components/auth/AuthFooter";
import { AuthHero } from "@/components/auth/AuthHero";
import { ResendCode } from "@/components/auth/ResendCode";
import { Spinner } from "@/components/ui/Spinner";
import { ApiError } from "@/lib/api-client";
import { forgotPassword } from "@/lib/api/users";
import { errorMessage } from "@/lib/error-message";
import { clearResetEmail, readResetEmail } from "@/lib/reset-email";

const RESEND_WAIT_MS = 30_000;

// sessionStorage doesn't announce changes within the tab; one read after hydration is enough.
function subscribeToNothing(): () => void {
  return () => {};
}

/** S7 (ask for a reset link) and S8 (check your email). The reply is the same
 * for every address, so this page never says whether an account exists. */
export default function ForgotPasswordPage() {
  // The email handed over from sign-in, read in a hydration-safe way: the server
  // and the first client render both see "", then React renders the stored one.
  const handedOver = useSyncExternalStore(subscribeToNothing, readResetEmail, () => "");
  const [typed, setTyped] = useState<string | null>(null);
  const email = typed ?? handedOver;
  const [sentTo, setSentTo] = useState<string | null>(null);
  const [resendAt, setResendAt] = useState(0);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");

  async function send() {
    const target = email.trim();
    if (!target || sending) return;
    setSending(true);
    setError("");
    try {
      await forgotPassword(target);
      setTyped(target); // keep it for "Resend link" once the hand-over is cleared
      clearResetEmail();
      setSentTo(target);
      setResendAt(Date.now() + RESEND_WAIT_MS);
    } catch (err) {
      const retryAfter = err instanceof ApiError ? Number(err.data?.retry_after) : NaN;
      if (Number.isFinite(retryAfter)) setResendAt(Date.now() + retryAfter * 1000);
      setError(errorMessage(err, "Couldn't reach the server. Try again."));
    } finally {
      setSending(false);
    }
  }

  return (
    <main className="grid min-h-dvh w-full grid-cols-1 grid-rows-[auto_1fr_auto] lg:grid-cols-[1.04fr_1fr] lg:grid-rows-none">
      <AuthHero />

      <div className="flex flex-col justify-center px-6 py-10 sm:px-12 sm:py-12">
        <div className="mx-auto flex w-full max-w-sm flex-col gap-6">
          {sentTo ? (
            <>
              <div className="flex flex-col gap-2">
                <h2 className="m-0 text-3xl font-semibold tracking-tight">Check your email</h2>
                <p className="m-0 text-sm font-light leading-relaxed text-v-muted">
                  If <span className="font-medium text-v-fg">{sentTo}</span> has an account, a password reset link is on
                  its way.
                </p>
                <p className="m-0 text-sm font-light leading-relaxed text-v-muted">
                  The link can be used once and expires in 1 hour.
                </p>
              </div>
              <p className="m-0 rounded-v-sm border border-v-line bg-v-soft/50 px-3.5 py-2.5 text-[12.5px] leading-relaxed text-v-muted">
                It may take a few minutes to arrive. Check your spam or promotions folder, and confirm you entered the
                correct email address.
              </p>
              {error ? (
                <span role="alert" className="text-[12.5px] text-v-danger">
                  {error}
                </span>
              ) : null}
              <Link
                href="/signin"
                className="flex w-full items-center justify-center rounded-v-sm border border-v-line-strong px-4.5 py-3.5 text-[15px] font-medium text-v-fg transition-colors hover:border-v-accent hover:text-v-accent"
              >
                Back to sign in
              </Link>
              <ResendCode
                availableAt={resendAt}
                onResend={() => void send()}
                busy={sending}
                prompt=""
                waiting="Resend available"
                action="Resend link"
              />
            </>
          ) : (
            <>
              <div className="flex flex-col gap-2">
                <h2 className="m-0 text-3xl font-semibold tracking-tight">Reset your password</h2>
                <p className="m-0 text-sm font-light leading-relaxed text-v-muted">
                  Enter the email you sign in with. We&apos;ll send you a link to choose a new password.
                </p>
              </div>
              <form
                className="flex flex-col gap-4"
                onSubmit={(e) => {
                  e.preventDefault();
                  void send();
                }}
              >
                <div className="flex flex-col gap-2.5">
                  <label htmlFor="reset-email" className="text-[13px] font-medium">
                    Email
                  </label>
                  <input
                    id="reset-email"
                    type="email"
                    autoComplete="email"
                    value={email}
                    onChange={(e) => setTyped(e.target.value)}
                    placeholder="you@organisation.org"
                    className="w-full box-border rounded-v-sm border border-v-line-strong bg-white px-3.5 py-3.5 text-[15.5px] text-v-fg focus:border-v-accent"
                  />
                </div>
                {error ? (
                  <span role="alert" className="text-[12.5px] text-v-danger">
                    {error}
                  </span>
                ) : null}
                <button
                  type="submit"
                  disabled={!email.trim() || sending}
                  className="mt-0.5 flex w-full cursor-pointer items-center justify-center gap-2.5 rounded-v-sm bg-v-fg px-4.5 py-3.5 text-[15px] font-semibold text-white transition-colors hover:bg-v-accent disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {sending ? <Spinner /> : null}
                  Email me a reset link
                </button>
              </form>
              <Link href="/signin" className="text-center text-xs font-medium text-v-accent hover:text-v-accent-deep">
                ← Back to sign in
              </Link>
            </>
          )}
        </div>
      </div>
      <AuthFooter />
    </main>
  );
}
