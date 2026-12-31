"use client";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { motion } from "framer-motion";
import { Check, Circle } from "lucide-react";
import { AuthHero } from "@/components/auth/AuthHero";
import { NoticeToast } from "@/components/ui/NoticeToast";
import { PasswordInput } from "@/components/ui/Field";
import { Spinner } from "@/components/ui/Spinner";
import { markWalkthroughPending } from "@/components/walkthrough";
import { ApiError, setOwnPassword } from "@/lib/api-client";
import { leaveNotice } from "@/lib/auth-notice";
import { clearSession, getSession, saveSession, type AuthSession } from "@/lib/auth-storage";
import { MISMATCH_MESSAGE, PASSWORD_RULES, passwordProblem } from "@/lib/password-rules";

const FIELD =
  "w-full box-border rounded-v-sm border bg-white px-3.5 py-3.5 text-[15.5px] text-v-fg focus:border-v-accent";

function initials(session: AuthSession): string {
  const words = (session.name || session.email.split("@")[0]).split(/[\s._-]+/).filter(Boolean);
  return (words.length > 1 ? words[0][0] + words[words.length - 1][0] : words[0]?.slice(0, 2) ?? "")
    .toUpperCase();
}

/** Shown after signing in with a temporary password; the only way on is a new one. */
export default function SetPasswordPage() {
  const router = useRouter();
  const [session, setSession] = useState<AuthSession | null>(null);
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [left, setLeft] = useState({ password: false, confirm: false });
  const [serverError, setServerError] = useState("");
  const [toast, setToast] = useState("");
  const [saving, setSaving] = useState(false);
  const closeToast = useCallback(() => setToast(""), []);

  useEffect(() => {
    const stored = getSession();
    if (!stored) router.replace("/");
    else if (!stored.mustChangePassword) router.replace("/dashboard");
    else setSession(stored);
  }, [router]);

  if (!session) return null;

  const problem = passwordProblem(password);
  const matches = password === confirm;
  const passwordError = serverError || (left.password && password && problem) || "";
  const confirmError = left.confirm && confirm && !matches ? MISMATCH_MESSAGE : "";
  const ready = !problem && matches && !saving;

  async function save() {
    if (!session || !ready) return;
    setSaving(true);
    setServerError("");
    setToast("");
    try {
      const data = await setOwnPassword(password);
      saveSession({
        accessToken: data.access_token,
        email: session.email,
        name: data.name?.trim() || session.name,
        orgId: data.org_id,
        role: data.role,
      });
      if (data.is_first_login) markWalkthroughPending();
      leaveNotice("password_updated");
      router.replace("/dashboard");
    } catch (err) {
      setSaving(false);
      if (err instanceof ApiError && err.status === 401) return; // Already on the way to sign-in.
      if (err instanceof ApiError && err.code === "not_temporary") {
        // Another tab has already done it.
        clearSession();
        router.replace("/");
      } else if (err instanceof ApiError && err.status === 400) {
        setServerError(err.message);
      } else {
        setToast("Couldn't save your password. Check your connection and try again.");
      }
    }
  }

  function signOut() {
    clearSession();
    router.replace("/");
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
          <div className="flex max-w-full items-center gap-2 self-start rounded-full bg-v-soft py-1 pl-1 pr-3.5">
            <span
              aria-hidden
              className="flex size-7 shrink-0 items-center justify-center rounded-full bg-v-accent text-[11px] font-semibold text-white"
            >
              {initials(session)}
            </span>
            <span className="truncate text-[13px] text-v-muted">{session.email}</span>
          </div>

          <div className="flex flex-col gap-2">
            <h1 className="m-0 text-3xl font-semibold tracking-tight">Choose your own password</h1>
            <p className="m-0 text-sm font-light leading-relaxed text-v-muted">
              You signed in with a temporary password from the VoicEra team. Choose one only you
              know to continue.
            </p>
          </div>

          <form
            className="flex flex-col gap-4"
            onSubmit={(e) => {
              e.preventDefault();
              save();
            }}
          >
            {/* Lets password managers save the new password under the right account. */}
            <input type="email" autoComplete="username" value={session.email} readOnly hidden />

            <div className="flex flex-col gap-2.5">
              <label htmlFor="new-password" className="text-[13px] font-medium">
                New password
              </label>
              <PasswordInput
                id="new-password"
                autoComplete="new-password"
                autoFocus
                value={password}
                onChange={(e) => {
                  setPassword(e.target.value);
                  setServerError("");
                }}
                onBlur={() => setLeft((l) => ({ ...l, password: true }))}
                aria-invalid={Boolean(passwordError)}
                aria-describedby="password-rules password-error"
                className={`${FIELD} ${passwordError ? "border-v-danger" : "border-v-line-strong"}`}
              />
              <ul id="password-rules" className="m-0 grid list-none grid-cols-2 gap-x-4 gap-y-1.5 p-0">
                {PASSWORD_RULES.map((rule) => {
                  const met = rule.test(password);
                  const Icon = met ? Check : Circle;
                  return (
                    <li
                      key={rule.label}
                      className={`flex items-center gap-1.5 text-[12.5px] ${met ? "text-emerald-700" : "text-v-muted"}`}
                    >
                      <Icon className="size-3.5 shrink-0" strokeWidth={met ? 2.5 : 1.75} aria-hidden />
                      {rule.label}
                      <span className="sr-only">{met ? " (met)" : " (not met yet)"}</span>
                    </li>
                  );
                })}
              </ul>
              <span id="password-error" role="alert" className="text-[12.5px] text-v-danger empty:hidden">
                {passwordError}
              </span>
            </div>

            <div className="flex flex-col gap-2.5">
              <label htmlFor="confirm-password" className="text-[13px] font-medium">
                Confirm new password
              </label>
              <PasswordInput
                id="confirm-password"
                autoComplete="new-password"
                value={confirm}
                onChange={(e) => setConfirm(e.target.value)}
                onBlur={() => setLeft((l) => ({ ...l, confirm: true }))}
                placeholder="Type it again"
                aria-invalid={Boolean(confirmError)}
                aria-describedby="confirm-error"
                className={`${FIELD} ${confirmError ? "border-v-danger" : "border-v-line-strong"}`}
              />
              <span id="confirm-error" role="alert" className="text-[12.5px] text-v-danger empty:hidden">
                {confirmError}
              </span>
            </div>

            <button
              type="submit"
              disabled={!ready}
              className="mt-0.5 flex w-full cursor-pointer items-center justify-center gap-2.5 rounded-v-sm bg-v-fg px-4.5 py-3.5 text-[15px] font-semibold text-white transition-colors hover:bg-v-accent disabled:cursor-not-allowed disabled:opacity-50"
            >
              {saving ? <Spinner /> : null}
              {saving ? "Saving" : "Save and continue"}
            </button>
          </form>

          <p className="m-0 text-center text-[13px] text-v-muted">
            Not you?{" "}
            <button
              type="button"
              onClick={signOut}
              className="cursor-pointer font-medium text-v-accent hover:text-v-accent-deep"
            >
              Sign out
            </button>
          </p>
        </motion.div>
      </div>
      {toast ? <NoticeToast tone="error" message={toast} onClose={closeToast} /> : null}
    </main>
  );
}
