"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { Monitor, PhoneCall as PhoneIcon, PhoneOff, Smartphone } from "lucide-react";
import { RoleCard } from "@/components/try/Ready";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Field";
import { Spinner } from "@/components/ui/Spinner";
import { getPhoneCallStatus, type CallRef, type DemoRole, type PhoneCallStatus, type TryAllowance } from "@/lib/api/try-agent";

/** How a phone test call ended: answered or not, and what was said. */
export interface PhoneOutcome {
  answered: boolean;
  status: string;
  /** Signed out: the free call is now used. */
  counted: boolean;
  transcript: { role: "agent" | "user"; text: string }[];
  allowance: TryAllowance | null;
}

/** Digits, spaces, dashes and one leading +; at least 10 digits. */
function looksLikePhone(value: string): boolean {
  const digits = value.replace(/\D/g, "");
  return /^\+?[\d\s-]+$/.test(value.trim()) && digits.length >= 10 && digits.length <= 15;
}

function clock(total: number): string {
  return `${String(Math.floor(total / 60)).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}`;
}

/** On "Your agent is ready", when the visitor chose their phone: their number
 * and "Call my phone". The number is sent once, for the dial, and never shown back in full. */
export function PhoneStart({
  callerId,
  workspace,
  starting,
  blocked,
  onCall,
  onBrowser,
}: {
  callerId: string | null;
  workspace: boolean;
  starting: boolean;
  /** The free phone call is used (signed out only): offer sign-up instead. */
  blocked: boolean;
  onCall: (phone: string) => void;
  /** Left out when a browser test can't be taken (today's are used). */
  onBrowser?: () => void;
}) {
  const [phone, setPhone] = useState("+91 ");
  // The number's error shows once the field is left with something typed, or Call is pressed.
  const [checked, setChecked] = useState(false);
  const valid = looksLikePhone(phone);
  const showError = checked && !valid;

  if (blocked) {
    return (
      <div className="mt-8 flex w-full flex-col gap-4 rounded-[14px] border border-v-line bg-white px-6 py-6 sm:px-7">
        <span className="flex size-10 items-center justify-center rounded-[10px] bg-v-pale text-v-accent">
          <Smartphone className="size-5" strokeWidth={1.8} />
        </span>
        <div className="flex flex-col gap-1.5">
          <h2 className="m-0 text-[20px] font-semibold tracking-tight">You&apos;ve used your free phone test</h2>
          <p className="m-0 text-[14.5px] leading-relaxed text-v-muted-2">
            Sign up free to keep calling your own phone. Your agent comes with you, with 60 phone minutes a day, plus 180 minutes of browser calls.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <Link
            href="/signup"
            className="inline-flex items-center justify-center rounded-[10px] bg-v-accent px-5 py-3 text-[14.5px] font-semibold text-white transition-colors hover:bg-v-accent-deep"
          >
            Sign up free
          </Link>
          {onBrowser ? (
            <button type="button" onClick={onBrowser} className="inline-flex items-center gap-2 text-[14.5px] font-semibold text-v-accent hover:text-v-accent-deep">
              <Monitor className="size-4" strokeWidth={1.9} />
              Test it in the browser instead
            </button>
          ) : null}
        </div>
      </div>
    );
  }

  return (
    <form
      className="mt-8 flex w-full flex-col gap-3"
      onSubmit={(e) => {
        e.preventDefault();
        if (starting) return;
        if (!valid) {
          setChecked(true);
          document.getElementById("try-phone")?.focus();
          return;
        }
        onCall(phone.trim());
      }}
    >
      <label htmlFor="try-phone" className="text-[14px] font-semibold">
        Your mobile number
      </label>
      <div className="flex flex-col gap-3 sm:flex-row">
        <Input
          id="try-phone"
          type="tel"
          inputMode="tel"
          autoComplete="tel"
          maxLength={20}
          value={phone}
          onChange={(e) => setPhone(e.target.value.replace(/[^\d+\s-]/g, ""))}
          // More than the prefilled "+91": something was typed.
          onBlur={() => setChecked(phone.replace(/\D/g, "").length > 2)}
          placeholder="+91 98765 43210"
          aria-invalid={showError || undefined}
          aria-describedby={showError ? "try-phone-error" : undefined}
          className="sm:flex-1 aria-[invalid=true]:border-v-danger"
        />
        <button
          type="submit"
          disabled={starting}
          className="inline-flex items-center justify-center gap-2.5 rounded-[10px] bg-v-accent px-6 py-3 text-[15px] font-semibold text-white transition-colors hover:bg-v-accent-deep disabled:cursor-not-allowed disabled:opacity-50"
        >
          {starting ? <Spinner /> : <PhoneIcon className="size-[18px]" strokeWidth={2} />}
          {starting ? "Calling…" : "Call my phone"}
        </button>
      </div>
      {showError ? (
        <span id="try-phone-error" className="text-[12.5px] text-v-danger">
          Enter a valid 10-digit mobile number, like +91 98765 43210.
        </span>
      ) : null}
      <p className="m-0 text-[13.5px] text-v-muted-2">
        {workspace
          ? `We call you from ${callerId ?? "the sandbox number"}. The call counts toward today's test minutes.`
          : `We call you once, free, from ${callerId ?? "a VoicEra number"}. Your number is used for this call only.`}
        {onBrowser ? (
          <>
            {" "}
            <button type="button" onClick={onBrowser} className="font-semibold text-v-accent underline underline-offset-4 hover:text-v-accent-deep">
              Use the browser instead
            </button>
          </>
        ) : null}
      </p>
    </form>
  );
}

/** While the agent calls the visitor's phone: ringing, on the call, then over.
 * The browser has no audio here, so the screen follows the call log. */
export function PhoneLive({
  callRef,
  to,
  role,
  maxSeconds,
  onEnded,
}: {
  callRef: CallRef;
  /** The visitor's number, masked by the server. */
  to: string;
  role: DemoRole;
  maxSeconds: number;
  onEnded: (seconds: number, outcome: PhoneOutcome) => void;
}) {
  const [status, setStatus] = useState<PhoneCallStatus | null>(null);
  const [elapsed, setElapsed] = useState(0);
  const [lost, setLost] = useState(false);
  // When the visitor picked up (state for the screen, the ref for the poller).
  const [answeredAt, setAnsweredAt] = useState<number | null>(null);
  const answeredRef = useRef<number | null>(null);
  const done = useRef(false);

  useEffect(() => {
    let cancelled = false;
    const started = Date.now();
    async function poll() {
      try {
        const s = await getPhoneCallStatus(callRef);
        if (cancelled || done.current) return;
        setStatus(s);
        const live = s.answered || s.status === "in_progress" || s.status === "in-progress";
        if (live && answeredRef.current === null) {
          answeredRef.current = Date.now();
          setAnsweredAt(answeredRef.current);
        }
        if (s.ended) {
          done.current = true;
          const fallback = answeredRef.current ? Math.round((Date.now() - answeredRef.current) / 1000) : 0;
          onEnded(s.seconds ?? fallback, {
            answered: answeredRef.current !== null || s.answered,
            status: s.response || s.status,
            counted: Boolean(s.counted),
            transcript: s.transcript ?? [],
            allowance: s.allowance ?? null,
          });
        }
      } catch {
        if (!cancelled) setLost(true);
      }
      // The call can't outlast the preview cap; stop asking well after it.
      if (!cancelled && !done.current && Date.now() - started > (maxSeconds + 90) * 1000) setLost(true);
    }
    void poll();
    const id = window.setInterval(() => void poll(), 2000);
    return () => {
      cancelled = true;
      window.clearInterval(id);
    };
  }, [callRef, maxSeconds, onEnded]);

  useEffect(() => {
    if (answeredAt === null) return;
    const id = window.setInterval(() => setElapsed(Math.round((Date.now() - answeredAt) / 1000)), 1000);
    return () => window.clearInterval(id);
  }, [answeredAt]);

  const onCall = answeredAt !== null;
  const title = onCall ? "You're on the call" : "Calling your phone…";
  const note = onCall
    ? "Talk to your agent on your phone. This page shows how it went when you hang up."
    : `Pick up the call to ${to}. It may take a few seconds to ring.`;

  return (
    <section className="mx-auto flex w-full max-w-[560px] flex-1 flex-col items-center px-4 pb-16 pt-14 text-center sm:px-6 animate-v-rise">
      <span className={`relative flex size-24 items-center justify-center rounded-full ${onCall ? "bg-v-accent text-white" : "bg-v-pale text-v-fg"}`}>
        {onCall ? null : <span className="absolute inset-0 animate-ping rounded-full bg-v-accent/15" />}
        <Smartphone className="relative size-9" strokeWidth={1.7} />
      </span>
      <h1 className="m-0 mt-7 text-[28px] font-semibold tracking-tight sm:text-[32px]">{title}</h1>
      <p className="m-0 mt-2 max-w-[44ch] text-[15px] text-v-muted-2">{note}</p>
      {onCall ? <span className="mt-4 font-mono text-[22px] font-semibold tabular-nums">{clock(elapsed)}</span> : null}
      <div className="mt-8 w-full">
        <RoleCard role={role} />
      </div>
      {lost ? (
        <div className="mt-6 flex flex-col items-center gap-3">
          <p className="m-0 text-[13.5px] text-v-muted-2">We can&apos;t see the call&apos;s status from here. If you&apos;ve hung up, see how it went.</p>
          <Button
            variant="outline"
            onClick={() => {
              if (done.current) return;
              done.current = true;
              onEnded(answeredAt ? Math.round((Date.now() - answeredAt) / 1000) : 0, {
                answered: answeredAt !== null,
                status: status?.status ?? "unknown",
                counted: Boolean(status?.counted),
                transcript: status?.transcript ?? [],
                allowance: status?.allowance ?? null,
              });
            }}
          >
            <PhoneOff className="size-4" strokeWidth={1.9} />
            I&apos;ve hung up
          </Button>
        </div>
      ) : (
        <p className="m-0 mt-6 font-mono text-[11px] uppercase tracking-[.14em] text-v-muted">
          {status ? status.status.replace(/[_-]/g, " ") : "placing the call"}
        </p>
      )}
    </section>
  );
}
