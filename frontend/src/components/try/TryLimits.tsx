"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { ArrowRight, Check, Clock3, PhoneCall, PhoneOff, RotateCcw } from "lucide-react";
import { Spinner } from "@/components/ui/Spinner";
import { UsageMeter, untilLabel } from "@/components/try/TrialUsage";

/** All of today's free browser tests are used: when new ones arrive, and sign-up. */
export function BrowserTriesUsed({
  resetsAt,
  limit,
  agentNames,
}: {
  resetsAt: string | null;
  limit: number;
  agentNames: string[];
}) {
  const [label, setLabel] = useState(() => untilLabel(resetsAt));
  useEffect(() => {
    const id = window.setInterval(() => setLabel(untilLabel(resetsAt)), 30_000);
    return () => window.clearInterval(id);
  }, [resetsAt]);

  return (
    <section className="mx-auto flex w-full max-w-[640px] flex-1 flex-col px-4 pb-16 pt-12 sm:px-6 sm:pt-16">
      <div className="v-rise-in overflow-hidden rounded-[16px] border border-v-line bg-white">
        <div className="flex flex-col gap-3 px-7 pb-6 pt-7">
          <span className="inline-flex w-fit items-center gap-1.5 rounded-[6px] bg-[#fff7ed] px-2 py-1 text-[12px] font-semibold text-[#9a3412]">
            <Clock3 className="size-3.5" strokeWidth={2.2} />
            Daily limit reached
          </span>
          <h1 className="m-0 text-[26px] font-semibold leading-tight tracking-[-.5px]">You&apos;ve used today&apos;s {limit} browser test calls</h1>
          <p className="m-0 text-[15px] leading-relaxed text-v-muted-2">
            New ones are available in <span className="font-semibold text-v-fg">{label}</span>. Sign up free to keep building now: every agent
            you built moves into your workspace, with 180 browser call minutes a day.
          </p>
        </div>
        <div className="flex flex-col gap-2 border-y border-v-line bg-v-bg/60 px-7 py-4">
          <div className="flex items-baseline justify-between text-[13.5px]">
            <span className="font-semibold">Browser test calls today</span>
            <span className="font-semibold tabular-nums text-v-muted">
              {limit} of {limit} used
            </span>
          </div>
          <UsageMeter used={limit} limit={limit} />
        </div>
        {agentNames.length ? (
          <div className="flex flex-col gap-2 px-7 py-4">
            <span className="text-[12.5px] font-semibold text-v-muted">Comes with you</span>
            <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
              {agentNames.slice(-4).map((n, i) => (
                <li key={`${n}-${i}`} className="flex items-center gap-2 text-[14px]">
                  <Check className="size-3.5 text-v-accent" strokeWidth={2.6} />
                  {n}
                </li>
              ))}
            </ul>
          </div>
        ) : null}
        <div className="flex flex-wrap items-center gap-4 border-t border-v-line px-7 py-5">
          <Link
            href="/signup"
            className="inline-flex items-center gap-2 rounded-[10px] bg-v-accent px-5 py-3 text-[14.5px] font-semibold text-white transition-colors hover:bg-v-accent-deep"
          >
            Sign up to keep building
            <ArrowRight className="size-4" strokeWidth={2.2} />
          </Link>
          <Link href="/signin" className="text-[14px] font-semibold text-v-accent hover:text-v-accent-deep">
            Sign in to sandbox
          </Link>
        </div>
      </div>
    </section>
  );
}

/** The phone call wasn't answered (or didn't go through): nothing was used. */
/** Why a phone test call wasn't answered, from how it ended. */
export function endReason(status: string): "busy" | "failed" | "no_answer" {
  return /busy/.test(status) ? "busy" : /fail|reject|cancel/.test(status) ? "failed" : "no_answer";
}

export function PhoneNotAnswered({
  to,
  status,
  retriesLeft,
  calling,
  error,
  onCallAgain,
  onEditNumber,
  onNewAgent,
}: {
  to: string;
  status: string;
  retriesLeft: number | null;
  calling: boolean;
  error: string;
  onCallAgain: () => void;
  onEditNumber: () => void;
  onNewAgent: () => void;
}) {
  const reason = { busy: `${to} was busy`, failed: `The call to ${to} didn't go through`, no_answer: `No answer on ${to}` }[endReason(status)];
  const outOfRetries = retriesLeft !== null && retriesLeft <= 0;
  return (
    <section className="mx-auto flex w-full max-w-[640px] flex-1 flex-col px-4 pb-16 pt-12 sm:px-6 sm:pt-16">
      <div className="v-rise-in overflow-hidden rounded-[16px] border border-v-line bg-white">
        <div className="flex items-start gap-4 px-7 pb-6 pt-7">
          <span className="flex size-11 shrink-0 items-center justify-center rounded-[12px] bg-[#fff7ed] text-[#b45309]">
            <PhoneOff className="size-5" strokeWidth={1.9} />
          </span>
          <div className="flex flex-col gap-1.5">
            <h1 className="m-0 text-[24px] font-semibold leading-tight tracking-[-.4px]">{reason}</h1>
            <p className="m-0 text-[15px] leading-relaxed text-v-muted-2">
              Your free phone test is still available: a call that isn&apos;t answered doesn&apos;t count. Pick up within 20 seconds when it rings.
            </p>
          </div>
        </div>
        <div className="flex items-center justify-between gap-4 border-y border-v-line bg-v-bg/60 px-7 py-3 text-[13.5px]">
          <span className="font-semibold">Free phone test</span>
          <span className="tabular-nums text-v-muted-2">
            1 left{retriesLeft !== null ? ` · ${retriesLeft} ${retriesLeft === 1 ? "retry" : "retries"} left today` : ""}
          </span>
        </div>
        {error ? <p className="m-0 mx-7 mt-4 rounded-v-md border border-v-danger-line bg-v-danger-pale px-4 py-3 text-[13.5px] text-v-danger">{error}</p> : null}
        <div className="flex flex-wrap items-center gap-3 px-7 py-5">
          <button
            type="button"
            onClick={onCallAgain}
            disabled={calling || outOfRetries}
            className="inline-flex items-center gap-2 rounded-[10px] bg-v-accent px-5 py-3 text-[14.5px] font-semibold text-white transition-colors hover:bg-v-accent-deep disabled:opacity-50"
          >
            {calling ? <Spinner /> : <PhoneCall className="size-4" strokeWidth={2} />}
            {calling ? "Calling…" : "Call again"}
          </button>
          <button
            type="button"
            onClick={onEditNumber}
            className="inline-flex items-center gap-2 rounded-[10px] border border-v-line-strong bg-white px-5 py-3 text-[14.5px] font-semibold text-v-fg transition-colors hover:bg-v-bg"
          >
            Edit number
          </button>
          <button type="button" onClick={onNewAgent} className="inline-flex items-center gap-1.5 text-[14px] font-semibold text-v-accent hover:text-v-accent-deep">
            <RotateCcw className="size-3.5" strokeWidth={2.2} />
            Build a new agent
          </button>
        </div>
        {outOfRetries ? (
          <p className="m-0 border-t border-v-line px-7 py-4 text-[13.5px] text-v-muted-2">
            That&apos;s all the retries for today. Try again tomorrow, or test it in your browser.
          </p>
        ) : null}
      </div>
    </section>
  );
}
