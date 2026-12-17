"use client";

import { Suspense, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { AuthHero } from "@/components/auth/AuthHero";
import { OrgInviteShare } from "@/components/auth/OrgInviteShare";
import { PasswordRulesList } from "@/components/auth/PasswordRulesList";
import { PasswordInput } from "@/components/ui/Field";
import { Spinner } from "@/components/ui/Spinner";
import { CODE_LENGTH, CodeInput } from "@/components/auth/CodeInput";
import { ResendCode } from "@/components/auth/ResendCode";
import { joinOrganisation, lookupInvitation, type InvitationLookup } from "@/lib/api/members";
import { getAuthOptions, requestSignUpCode, verifySignUpCode } from "@/lib/api/users";
import { signup } from "@/lib/api-client";
import { ApiError } from "@/lib/api/http";
import type { AuthOptions } from "@/lib/api-types";
import { saveSession } from "@/lib/auth-storage";
import { DemoAgentNote } from "@/components/auth/DemoAgentNote";
import { errorMessage } from "@/lib/error-message";
import { landingAfterAuth } from "@/lib/first-run";
import { passwordRulesMet } from "@/lib/password-rules";
import { saveResetEmail } from "@/lib/reset-email";

const authInputClass =
  "w-full box-border rounded-v-sm border border-v-line-strong bg-white px-3.5 py-3.5 text-[15.5px] text-v-fg focus:border-v-accent";

type SignupStep = "details" | "code" | "organisation" | "done";

const STEP_LABELS: Record<Exclude<SignupStep, "done">, string> = {
  details: "Step 1 of 3 · Your details",
  code: "Step 2 of 3 · Confirm email",
  organisation: "Step 3 of 3 · Your organisation",
};

const EXISTING_ACCOUNT_NOTICE =
  "You already have a VoicEra account with this email. The new organisation will be added to it, and your password stays the same.";

const eyebrowClass = "font-mono text-[10px] font-semibold uppercase tracking-[.14em] text-v-muted";

const primaryButtonClass =
  "mt-0.5 flex w-full cursor-pointer items-center justify-center gap-2.5 rounded-v-sm bg-v-fg px-4.5 py-3.5 text-[15px] font-semibold text-white transition-colors hover:bg-v-accent disabled:cursor-not-allowed disabled:opacity-50";

const linkClass =
  "cursor-pointer font-medium text-v-accent hover:text-v-accent-deep disabled:cursor-not-allowed disabled:opacity-50";

function ErrorLine({ message }: { message: string }) {
  return message ? (
    <span role="alert" className="text-[12.5px] text-v-danger">
      {message}
    </span>
  ) : null;
}

function isExistingAccountPasswordError(message: string): boolean {
  const m = message.toLowerCase();
  return (
    (m.includes("password") && m.includes("existing")) ||
    m.includes("invalid password")
  );
}

function finishAuth(
  data: {
    status: string;
    message?: string;
    access_token?: string;
    org_id?: string;
    role?: string;
    name?: string | null;
    is_first_login?: boolean;
  },
  email: string,
  orgName?: string,
) {
  if (data.status === "fail" || !data.access_token || !data.org_id || !data.role) {
    return data.message ?? "Something went wrong. Try again.";
  }
  saveSession({
    accessToken: data.access_token,
    email: email.trim().toLowerCase(),
    name: data.name?.trim() || undefined,
    orgId: data.org_id,
    orgName,
    role: data.role,
  });
  return null;
}

export default function SignUpPage() {
  return (
    <Suspense
      fallback={
        <main className="flex min-h-screen w-full items-center justify-center">
          <Spinner />
        </main>
      }
    >
      <SignUpPageInner />
    </Suspense>
  );
}

function SignUpPageInner() {
  const searchParams = useSearchParams();
  // Read once: the invite token is stripped from the address bar right after.
  const [inviteToken] = useState(() => searchParams.get("invite"));
  // Old shared links (/signup?org=<id>) no longer let anyone in.
  const legacyOrgLink = searchParams.has("org");

  // Keep the invite token out of history and bookmarks; an emailed link proves the address.
  useEffect(() => {
    if (inviteToken) window.history.replaceState(null, "", "/signup");
  }, [inviteToken]);

  // Until (or unless) these load, sign-up starts without a code; if the server
  // requires one it says so and the page asks for it then.
  const [options, setOptions] = useState<AuthOptions | null>(null);

  useEffect(() => {
    let cancelled = false;
    getAuthOptions()
      .then((loaded) => {
        if (!cancelled) setOptions(loaded);
      })
      .catch(() => {
        /* email features stay hidden */
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <main className="grid min-h-screen w-full grid-cols-1 lg:grid-cols-[1.04fr_1fr]">
      <AuthHero />

      <div className="flex flex-col justify-center px-6 py-10 sm:px-12 sm:py-12">
        <div className="mx-auto flex w-full max-w-sm flex-col gap-6">
          {inviteToken ? (
            <InviteJoin key={inviteToken} token={inviteToken} emailEnabled={options?.email_enabled ?? false} />
          ) : legacyOrgLink ? (
            <InvitationNeeded />
          ) : (
            <CreateOrganisationSignup verificationRequired={options?.email_verification_required ?? false} />
          )}
        </div>
      </div>
    </main>
  );
}

function SignInLink() {
  return (
    <p className="text-center text-xs text-v-muted">
      Already have an account?{" "}
      <Link href="/signin" className="font-medium text-v-accent hover:text-v-accent-deep">
        Sign in
      </Link>
    </p>
  );
}

function InvitationNeeded() {
  return (
    <>
      <div className="flex flex-col gap-2">
        <h2 className="m-0 text-3xl font-semibold tracking-tight">Invitation needed</h2>
        <p className="m-0 text-sm font-light leading-relaxed text-v-muted">
          Joining needs an invitation link from your organisation&apos;s Super admin or an Admin.
        </p>
        <p className="m-0 text-[12.5px] font-light leading-relaxed text-v-muted">
          Ask them to invite your email from Members; the link they send works once, for you only.
        </p>
      </div>
      <Link href="/signup" className={primaryButtonClass}>
        Create a new organisation instead
      </Link>
      <SignInLink />
    </>
  );
}

/** /signup?invite=<token>: join the inviting organisation with the role the
 * invitation carries. The email is fixed by the invitation. */
function InviteJoin({ token, emailEnabled }: { token: string; emailEnabled: boolean }) {
  const router = useRouter();
  const [invite, setInvite] = useState<InvitationLookup | null>(null);
  const [lookupFailure, setLookupFailure] = useState<"invalid" | "unavailable" | null>(null);
  const [lookupAttempt, setLookupAttempt] = useState(0);
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let cancelled = false;
    lookupInvitation(token)
      .then((data) => {
        if (!cancelled) setInvite(data);
      })
      .catch((err) => {
        // Only a 404 means the link itself is dead; anything else (offline,
        // 5xx, rate limit) may succeed on retry.
        if (!cancelled) setLookupFailure(err instanceof ApiError && err.status === 404 ? "invalid" : "unavailable");
      });
    return () => {
      cancelled = true;
    };
  }, [token, lookupAttempt]);

  // Someone who already has a VoicEra account joins with that password.
  const existingAccount = invite?.account_exists ?? false;
  const canSubmit = existingAccount
    ? password.length > 0
    : fullName.trim().length > 0 && passwordRulesMet(password) && password === confirmPassword;

  async function handleJoin() {
    if (!invite || !canSubmit || submitting) return;
    setSubmitting(true);
    setError("");
    try {
      // New accounts get the profile name; an existing account keeps its own.
      const data = await joinOrganisation(
        invite.email,
        password,
        token,
        existingAccount ? undefined : fullName.trim(),
      );
      const err = finishAuth(data, invite.email, invite.org_name);
      if (err) {
        setError(err);
        setSubmitting(false);
        return;
      }
      router.push(landingAfterAuth(data.is_first_login));
    } catch (err) {
      const message = errorMessage(err, "Couldn't complete your join. Try again.");
      setError(
        isExistingAccountPasswordError(message)
          ? emailEnabled
            ? "That password doesn't match your existing VoicEra account. To reset it, use Forgot password? above."
            : "That password doesn't match your existing VoicEra account. Sign in instead if you forgot it."
          : message,
      );
      setSubmitting(false);
    }
  }

  if (lookupFailure === "invalid") {
    return (
      <>
        <div className="flex flex-col gap-2">
          <span className={eyebrowClass}>Invitation</span>
          <h2 className="m-0 text-3xl font-semibold tracking-tight">This link no longer works</h2>
          <p className="m-0 text-sm font-light leading-relaxed text-v-muted">
            Invitation links work once and expire after 7 days. If you&apos;ve already joined, sign in. Otherwise, ask
            the person who invited you to send a new one.
          </p>
        </div>
        <Link href="/signin" className={primaryButtonClass}>
          Sign in
        </Link>
      </>
    );
  }

  if (lookupFailure === "unavailable") {
    return (
      <>
        <div className="flex flex-col gap-2">
          <span className={eyebrowClass}>Invitation</span>
          <h2 className="m-0 text-3xl font-semibold tracking-tight">Couldn&apos;t check this link</h2>
          <p className="m-0 text-sm font-light leading-relaxed text-v-muted">
            This can happen when you&apos;re offline or VoicEra is briefly unavailable.
          </p>
        </div>
        <button
          type="button"
          className={primaryButtonClass}
          onClick={() => {
            setLookupFailure(null);
            setLookupAttempt((n) => n + 1);
          }}
        >
          Try again
        </button>
      </>
    );
  }

  if (!invite) {
    return (
      <div className="flex items-center justify-center gap-2 py-10 text-sm text-v-muted">
        <Spinner light={false} /> Checking your invitation…
      </div>
    );
  }

  return (
    <>
      <div className="flex flex-col gap-2">
        <span className={eyebrowClass}>You&apos;re invited</span>
        <h2 className="m-0 text-3xl font-semibold tracking-tight">
          Join {invite.org_name}
        </h2>
        <p className="m-0 text-sm font-light leading-relaxed text-v-muted">
          You&apos;ll join as <span className="font-medium text-v-fg">{invite.role_label}</span>.
          {invite.expires_at ? ` This invitation expires ${new Date(invite.expires_at).toLocaleString()}.` : null}
        </p>
      </div>

      <form
        className="flex flex-col gap-4"
        onSubmit={(e) => {
          e.preventDefault();
          void handleJoin();
        }}
      >
        <div className="flex flex-col gap-2.5">
          <label htmlFor="inv-email" className="text-[13px] font-medium">
            Email
          </label>
          <input
            id="inv-email"
            type="email"
            value={invite.email}
            readOnly
            aria-readonly="true"
            className={`${authInputClass} bg-v-soft/50 text-v-muted-2`}
          />
          <p className="m-0 text-[12px] font-light text-v-muted">The invitation is for this email only.</p>
        </div>

        {!existingAccount ? (
          <div className="flex flex-col gap-2.5">
            <label htmlFor="inv-name" className="text-[13px] font-medium">
              Full name
            </label>
            <input
              id="inv-name"
              type="text"
              autoComplete="name"
              value={fullName}
              onChange={(e) => setFullName(e.target.value)}
              placeholder="Jane Doe"
              className={authInputClass}
            />
          </div>
        ) : null}

        <div className="flex flex-col gap-2.5">
          <div className="flex items-center justify-between">
            <label htmlFor="inv-password" className="text-[13px] font-medium">
              {existingAccount ? "Your VoicEra password" : "Password"}
            </label>
            {existingAccount && emailEnabled ? (
              <button
                type="button"
                onClick={() => {
                  saveResetEmail(invite.email);
                  router.push("/forgot-password");
                }}
                className={`text-[12.5px] ${linkClass}`}
              >
                Forgot password?
              </button>
            ) : null}
          </div>
          <PasswordInput
            id="inv-password"
            autoComplete={existingAccount ? "current-password" : "new-password"}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder={existingAccount ? "Enter your password" : "Create a password"}
            className={authInputClass}
          />
          {existingAccount ? (
            <p className="m-0 text-[12px] font-light leading-relaxed text-v-muted">
              You already have a VoicEra account with this email. Use its password to add {invite.org_name}.
            </p>
          ) : (
            <PasswordRulesList password={password} />
          )}
        </div>

        {!existingAccount ? (
          <div className="flex flex-col gap-2.5">
            <label htmlFor="inv-confirm" className="text-[13px] font-medium">
              Confirm password
            </label>
            <PasswordInput
              id="inv-confirm"
              autoComplete="new-password"
              value={confirmPassword}
              onChange={(e) => setConfirmPassword(e.target.value)}
              placeholder="Type it again"
              className={authInputClass}
            />
            {confirmPassword && password !== confirmPassword ? (
              <span className="text-[12.5px] text-v-danger">Passwords don&apos;t match</span>
            ) : null}
          </div>
        ) : null}

        <ErrorLine message={error} />

        <button type="submit" disabled={!canSubmit || submitting} className={primaryButtonClass}>
          {submitting ? <Spinner /> : null}
          {submitting ? "Joining…" : `Join ${invite.org_name}`}
        </button>
      </form>

      <SignInLink />
    </>
  );
}

/**
 * Create a new organisation. With email verification on: your details, a code
 * emailed to the address, then the organisation (S3, S4, S6). Without it: your
 * details, then the organisation.
 */
function CreateOrganisationSignup({ verificationRequired }: { verificationRequired: boolean }) {
  const router = useRouter();
  const [step, setStep] = useState<SignupStep>("details");

  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [organisationName, setOrganisationName] = useState("");

  const [code, setCode] = useState("");
  const [codeInvalid, setCodeInvalid] = useState(false);
  const [resendAt, setResendAt] = useState(0);
  const [sendingCode, setSendingCode] = useState(false);
  const [verifying, setVerifying] = useState(false);
  // Kept in memory only, and dropped when the email changes.
  const [verification, setVerification] = useState<{ token: string; accountExists: boolean } | null>(null);

  const [submitting, setSubmitting] = useState(false);
  const [createdOrg, setCreatedOrg] = useState<{ orgName: string; next: string } | null>(null);
  const [error, setError] = useState("");

  const target = email.trim().toLowerCase();
  const mismatch = confirmPassword.length > 0 && password !== confirmPassword;
  const detailsValid =
    fullName.trim().length > 0 &&
    /\S+@\S+\.\S+/.test(email) &&
    passwordRulesMet(password) &&
    password === confirmPassword;
  const canCreate = organisationName.trim().length > 0;
  const accountExists = verification?.accountExists ?? false;

  async function sendCode() {
    setSendingCode(true);
    setError("");
    try {
      const sent = await requestSignUpCode(target);
      setResendAt(Date.now() + sent.resend_after * 1000);
      setCode("");
      setCodeInvalid(false);
      setStep("code");
    } catch (err) {
      const retryAfter = err instanceof ApiError ? Number(err.data?.retry_after) : NaN;
      if (err instanceof ApiError && err.code === "resend_too_soon" && Number.isFinite(retryAfter)) {
        // The code sent moments ago still works.
        setResendAt(Date.now() + retryAfter * 1000);
        setStep("code");
      } else if (err instanceof ApiError && err.code === "too_many_requests" && Number.isFinite(retryAfter)) {
        setResendAt(Date.now() + retryAfter * 1000); // no resend link until the limit resets
      }
      setError(errorMessage(err, "We couldn't send the email just now. Try again in a minute."));
    } finally {
      setSendingCode(false);
    }
  }

  async function verify() {
    if (code.length !== CODE_LENGTH || verifying) return;
    setVerifying(true);
    setError("");
    try {
      const proof = await verifySignUpCode(target, code);
      setVerification({ token: proof.email_verification_token, accountExists: proof.account_exists });
      setStep("organisation");
    } catch (err) {
      setCodeInvalid(err instanceof ApiError && (err.code === "wrong_code" || err.code === "code_expired"));
      setError(errorMessage(err, "Couldn't reach the server. Try again."));
    } finally {
      setVerifying(false);
    }
  }

  function continueFromDetails() {
    if (!detailsValid || sendingCode) return;
    setError("");
    if (verificationRequired && !verification) {
      void sendCode();
    } else {
      setStep("organisation");
    }
  }

  async function handleCreateOrg() {
    if (!canCreate || submitting) return;
    setSubmitting(true);
    setError("");
    try {
      // An existing account keeps its password; it is sent only for a new one.
      const data = await signup(
        target,
        accountExists ? undefined : password,
        organisationName.trim(),
        fullName.trim(),
        verification?.token,
      );
      const err = finishAuth(data, target, organisationName.trim());
      if (err) {
        setError(err);
        return;
      }
      setCreatedOrg({ orgName: organisationName.trim(), next: landingAfterAuth(data.is_first_login) });
      setStep("done");
    } catch (err) {
      const message = errorMessage(err, "Couldn't reach the server. Try again.");
      const reason = err instanceof ApiError ? err.code : undefined;
      if (reason === "verification_required") {
        // Verification was switched on mid-way: confirm the email now.
        await sendCode();
      } else if (reason === "verification_expired") {
        setVerification(null);
        setCode("");
        setResendAt(0);
        setStep("code");
        setError(message);
      } else if (isExistingAccountPasswordError(message)) {
        setStep("details");
        setError("That password doesn't match your existing account. Re-enter it above, or sign in if you forgot it.");
      } else {
        setError(message);
      }
    } finally {
      setSubmitting(false);
    }
  }

  function stepLabel(current: Exclude<SignupStep, "done">) {
    return verificationRequired ? (
      <span className={eyebrowClass}>{STEP_LABELS[current]}</span>
    ) : null;
  }

  if (step === "done" && createdOrg) {
    return <OrgInviteShare orgName={createdOrg.orgName} onContinue={() => router.push(createdOrg.next)} />;
  }

  return (
    <>
      {step === "details" ? (
        <>
          <div className="flex flex-col gap-2">
            {stepLabel("details")}
            <h2 className="m-0 text-3xl font-semibold tracking-tight">Create your sandbox</h2>
            <p className="m-0 text-sm font-light leading-relaxed text-v-muted">
              Free to build and test. No card required.
            </p>
          </div>
          <DemoAgentNote />

          <form
            className="flex flex-col gap-4"
            onSubmit={(e) => {
              e.preventDefault();
              continueFromDetails();
            }}
          >
            <div className="flex flex-col gap-2.5">
              <label htmlFor="su-name" className="text-[13px] font-medium">
                Full name
              </label>
              <input
                id="su-name"
                type="text"
                autoComplete="name"
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                placeholder="Jane Doe"
                className={authInputClass}
              />
            </div>

            <div className="flex flex-col gap-2.5">
              <label htmlFor="su-email" className="text-[13px] font-medium">
                Email
              </label>
              <input
                id="su-email"
                type="email"
                autoComplete="email"
                value={email}
                onChange={(e) => {
                  setEmail(e.target.value);
                  setVerification(null);
                }}
                placeholder="you@organisation.org"
                disabled={sendingCode}
                aria-describedby={verificationRequired ? "su-email-hint" : undefined}
                className={authInputClass}
              />
              {verificationRequired ? (
                <p id="su-email-hint" className="m-0 text-[12px] font-light text-v-muted">
                  We&apos;ll email a 6-digit code to confirm this address.
                </p>
              ) : null}
            </div>

            <div className="flex flex-col gap-2.5">
              <label htmlFor="su-password" className="text-[13px] font-medium">
                Password
              </label>
              <PasswordInput
                id="su-password"
                autoComplete="new-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Create a password"
                className={authInputClass}
              />
              <PasswordRulesList password={password} />
            </div>

            <div className="flex flex-col gap-2.5">
              <label htmlFor="confirm-password" className="text-[13px] font-medium">
                Confirm password
              </label>
              <PasswordInput
                id="confirm-password"
                autoComplete="new-password"
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
                placeholder="Type it again"
                aria-invalid={mismatch || undefined}
                className={authInputClass}
              />
              {mismatch ? <span className="text-[12.5px] text-v-danger">Passwords don&apos;t match</span> : null}
            </div>

            <ErrorLine message={error} />

            <button type="submit" disabled={!detailsValid || sendingCode} className={primaryButtonClass}>
              {sendingCode ? <Spinner /> : null}
              {sendingCode ? "Sending code" : "Continue"}
            </button>
          </form>
        </>
      ) : step === "code" ? (
        <>
          <div className="flex flex-col gap-2">
            {stepLabel("code")}
            <h2 className="m-0 text-3xl font-semibold tracking-tight">Confirm your email</h2>
            <p className="m-0 text-sm font-light leading-relaxed text-v-muted">
              Enter the 6-digit code we sent to <span className="font-medium text-v-fg">{target}</span>. It expires in 10
              minutes.
            </p>
          </div>

          <form
            className="flex flex-col gap-4"
            onSubmit={(e) => {
              e.preventDefault();
              void verify();
            }}
          >
            <CodeInput
              label="Confirmation code"
              value={code}
              onChange={(digits) => {
                setCode(digits);
                setCodeInvalid(false);
              }}
              invalid={codeInvalid}
              describedBy={error ? "su-code-error" : undefined}
              disabled={verifying}
              autoFocus
            />
            {error ? (
              <span id="su-code-error" role="alert" className="text-[12.5px] text-v-danger">
                {error}
              </span>
            ) : null}
            <button type="submit" disabled={code.length !== CODE_LENGTH || verifying} className={primaryButtonClass}>
              {verifying ? <Spinner /> : null}
              Confirm and continue
            </button>
          </form>

          <ResendCode
            availableAt={resendAt}
            onResend={() => void sendCode()}
            busy={sendingCode || verifying}
            prompt="Didn't get it? Check spam, or"
            action="resend the code"
          />
          <button
            type="button"
            onClick={() => {
              setStep("details");
              setCode("");
              setError("");
            }}
            disabled={verifying || sendingCode}
            className={`text-center text-xs ${linkClass}`}
          >
            ← Change email
          </button>
        </>
      ) : (
        <>
          <div className="flex flex-col gap-2">
            {stepLabel("organisation")}
            <h2 className="m-0 text-3xl font-semibold tracking-tight">Your organisation</h2>
            <p className="m-0 text-sm font-light leading-relaxed text-v-muted">
              Agents and call logs live inside an organisation. To join an existing one, open the invitation
              link your organisation&apos;s Super admin or an Admin sent you.
            </p>
          </div>

          <form
            className="flex flex-col gap-4"
            onSubmit={(e) => {
              e.preventDefault();
              void handleCreateOrg();
            }}
          >
            {accountExists ? (
              <p className="m-0 rounded-v-sm border border-v-line bg-v-soft/50 px-3.5 py-2.5 text-[12.5px] leading-relaxed text-v-muted">
                {EXISTING_ACCOUNT_NOTICE}{" "}
                <Link href="/signin" className={linkClass}>
                  Sign in instead
                </Link>
              </p>
            ) : null}
            <div className="flex flex-col gap-2.5">
              <label htmlFor="org-name" className="text-[13px] font-medium">
                Organisation name
              </label>
              <input
                id="org-name"
                type="text"
                autoComplete="organization"
                maxLength={100}
                value={organisationName}
                onChange={(e) => setOrganisationName(e.target.value)}
                placeholder="COSS India"
                className={authInputClass}
              />
            </div>

            <ErrorLine message={error} />

            <button type="submit" disabled={!canCreate || submitting} className={primaryButtonClass}>
              {submitting ? <Spinner /> : null}
              {submitting ? "Creating organisation" : "Create organisation"}
            </button>
          </form>

          <button
            type="button"
            onClick={() => {
              setStep("details");
              setError("");
            }}
            disabled={submitting}
            className="cursor-pointer text-center text-xs font-medium text-v-muted hover:text-v-accent disabled:cursor-not-allowed disabled:opacity-50"
          >
            ← Back to account details
          </button>
        </>
      )}

      <SignInLink />
    </>
  );
}
