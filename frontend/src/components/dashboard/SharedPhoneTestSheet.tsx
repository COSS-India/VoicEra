"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { AlertTriangle, FileText, Info, Languages, Laptop, Phone, PhoneCall, RotateCcw } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Sheet, SheetHeader } from "@/components/ui/Sheet";
import { PhoneTimeToday } from "@/components/dashboard/SandboxTelephony";
import { Spinner } from "@/components/ui/Spinner";
import { useTranscriptTranslation } from "@/hooks/useTranscriptTranslation";
import { fetchCallTranscriptText, getCall } from "@/lib/api/calls";
import { startSandboxTestCall } from "@/lib/api/sandbox";
import type { AgentApiResponse, CallLogItem } from "@/lib/api-types";
import { maskPhoneNumber } from "@/lib/format";
import {
  callPhase,
  endedOutcome,
  formatClock,
  isIndianMobile,
  minutesLabel,
  refusalOf,
  talkSeconds,
  timeUntil,
  wholeMinutes,
  type Refusal,
  type SharedPhone,
} from "@/lib/shared-phone";
import { parseTranscript, TRANSLATION_LANG, type TranscriptLine } from "@/lib/transcript";

/** How often the page reads the call while it rings or runs. */
const POLL_MS = 2000;
/** Consecutive failed reads before the page stops following the call. */
const MAX_POLL_FAILURES = 5;
/** Ring time on top of the call limit before the page stops following a call that never reports its end. */
const FOLLOW_SLACK_SECONDS = 120;

type Stage =
  | { kind: "form" }
  | { kind: "placing" }
  | { kind: "following"; callId: string; to: string }
  | { kind: "refused"; refusal: Refusal; to: string }
  | { kind: "error"; message: string }
  | { kind: "lost"; callId: string };

interface SharedPhoneTestSheetProps {
  agent: AgentApiResponse;
  phone: SharedPhone;
  /** Re-read today's phone time (after a call ends). */
  onRefreshPhone: () => Promise<void>;
  /** Offered when today's phone time is used up, for agents that can be tested in the browser. */
  onTestBrowser?: () => void;
  onClose: () => void;
}

/** "Test by phone" on the sandbox's shared number: the user's own mobile gets a
 * call from the agent. Follows the call (ringing, in call, ended) and explains
 * every refusal the backend can give. */
export function SharedPhoneTestSheet({ agent, phone, onRefreshPhone, onTestBrowser, onClose }: SharedPhoneTestSheetProps) {
  const [national, setNational] = useState("");
  const [stage, setStage] = useState<Stage>({ kind: "form" });
  const [call, setCall] = useState<CallLogItem | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const [transcript, setTranscript] = useState<TranscriptLine[] | null>(null);
  const [transcriptState, setTranscriptState] = useState<"idle" | "loading" | "missing">("idle");
  const failures = useRef(0);

  const callMax = phone.callMaxSeconds ?? 180;
  const callMinutes = Math.round(callMax / 60);
  const validNumber = isIndianMobile(national);
  const toNumber = `+91${national}`;
  const phase = call ? callPhase(call) : null;

  // Follow the call until it ends.
  useEffect(() => {
    if (stage.kind !== "following") return;
    const startedAt = Date.now();
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;

    async function read() {
      if (stopped || stage.kind !== "following") return;
      try {
        const latest = await getCall(stage.callId);
        if (stopped) return;
        failures.current = 0;
        setCall(latest);
        if (callPhase(latest) === "ended") {
          void onRefreshPhone();
          return;
        }
      } catch {
        failures.current += 1;
        if (failures.current >= MAX_POLL_FAILURES) {
          if (!stopped) setStage({ kind: "lost", callId: stage.callId });
          return;
        }
      }
      if ((Date.now() - startedAt) / 1000 > callMax + FOLLOW_SLACK_SECONDS) {
        if (!stopped) setStage({ kind: "lost", callId: stage.callId });
        return;
      }
      timer = setTimeout(read, POLL_MS);
    }

    void read();
    return () => {
      stopped = true;
      if (timer) clearTimeout(timer);
    };
  }, [stage, callMax, onRefreshPhone]);

  // A ticking clock while the call is live.
  useEffect(() => {
    if (phase !== "in_call") return;
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, [phase]);

  const placeCall = useCallback(async () => {
    if (!validNumber) return;
    setStage({ kind: "placing" });
    setCall(null);
    setTranscript(null);
    setTranscriptState("idle");
    failures.current = 0;
    try {
      const { call_id } = await startSandboxTestCall(agent.agent_id, toNumber);
      setStage({ kind: "following", callId: call_id, to: toNumber });
    } catch (err) {
      const refusal = refusalOf(err);
      if (refusal) {
        setStage({ kind: "refused", refusal, to: toNumber });
        if (refusal === "DAILY_LIMIT") void onRefreshPhone();
      } else {
        setStage({ kind: "error", message: err instanceof Error ? err.message : "Something went wrong." });
      }
    }
  }, [agent.agent_id, onRefreshPhone, toNumber, validNumber]);

  async function showTranscript(callId: string) {
    setTranscriptState("loading");
    try {
      const lines = parseTranscript(await fetchCallTranscriptText(callId));
      setTranscript(lines.length ? lines : null);
      setTranscriptState(lines.length ? "idle" : "missing");
    } catch {
      setTranscriptState("missing");
    }
  }

  function backToForm() {
    setStage({ kind: "form" });
    setCall(null);
    setTranscript(null);
    setTranscriptState("idle");
  }

  const busy = stage.kind === "placing" || (stage.kind === "following" && phase !== "ended");

  return (
    <Sheet open onClose={onClose}>
      <SheetHeader
        title={agent.name}
        subtitle="Test by phone"
        icon={<Phone className="size-4" strokeWidth={1.75} />}
        onClose={onClose}
      />

      <div className="flex flex-1 flex-col gap-5 overflow-y-auto p-5">
        <section className="flex flex-col gap-1.5" aria-label="Phone number">
          <span className="text-[14px] font-semibold">Phone number</span>
          <div className="flex items-center justify-between gap-3 rounded-v-sm bg-v-soft px-3.5 py-3">
            <span className="font-mono text-[13.5px] text-v-fg">{phone.callerId ?? "Shared sandbox number"}</span>
            <span className="shrink-0 rounded-full bg-v-pale px-2 py-0.5 text-[11px] font-semibold text-v-accent">
              Shared sandbox number
            </span>
          </div>
          <p className="text-[12.5px] leading-relaxed text-v-muted">
            Used as caller ID for every sandbox call. Nothing to attach.
          </p>
        </section>

        <section className="flex flex-col gap-3 rounded-v-md border border-v-line bg-white p-4" aria-live="polite">
          {stage.kind === "form" || stage.kind === "placing" ? (
            <CallForm
              national={national}
              setNational={setNational}
              valid={validNumber}
              placing={stage.kind === "placing"}
              callerId={phone.callerId}
              callMinutes={callMinutes}
              onCall={placeCall}
            />
          ) : stage.kind === "following" ? (
            phase === "ended" && call ? (
              <CallEnded
                call={call}
                phone={phone}
                transcript={transcript}
                transcriptState={transcriptState}
                onShowTranscript={() => void showTranscript(call.call_id)}
                onAgain={backToForm}
              />
            ) : phase === "in_call" && call ? (
              <div className="flex flex-col gap-3">
                <span className="inline-flex w-fit items-center gap-2 rounded-full bg-v-ok-tint px-2.5 py-1 text-[12px] font-semibold text-v-ok-ink">
                  <span className="size-1.5 rounded-full bg-v-ok" /> In call
                </span>
                <span className="text-[16px] font-semibold">Connected to {agent.name}</span>
                <span className="font-mono text-[28px] font-semibold tracking-tight">
                  {formatClock(talkSeconds(call, now))}
                  <span className="text-[16px] font-normal text-v-muted"> of {formatClock(callMax)}</span>
                </span>
                <div className="h-1.5 overflow-hidden rounded-full bg-v-track" aria-hidden="true">
                  <div
                    className="h-full rounded-full bg-v-accent transition-[width] duration-1000"
                    style={{ width: `${Math.min(100, (talkSeconds(call, now) / callMax) * 100)}%` }}
                  />
                </div>
                <p className="flex items-start gap-1.5 text-[12.5px] leading-relaxed text-v-muted">
                  <Info className="mt-0.5 size-3.5 shrink-0" strokeWidth={1.75} />
                  The agent says when 30 seconds are left. To end the call, hang up on your phone.
                </p>
              </div>
            ) : (
              <div className="flex flex-col gap-2.5">
                <span className="flex items-center gap-2 text-[16px] font-semibold">
                  <Spinner light={false} /> Calling {maskPhoneNumber(stage.to)}…
                </span>
                <p className="text-[13px] leading-relaxed text-v-muted-2">
                  Your phone will ring from {phone.callerId ?? "the shared sandbox number"}. Pick up to talk to{" "}
                  {agent.name}.
                </p>
                <p className="text-[12.5px] text-v-muted">To stop, decline the call on your phone.</p>
              </div>
            )
          ) : stage.kind === "refused" ? (
            <RefusedState
              refusal={stage.refusal}
              phone={phone}
              national={national}
              setNational={setNational}
              valid={validNumber}
              onRetry={placeCall}
              onEdit={backToForm}
              onTestBrowser={onTestBrowser}
            />
          ) : stage.kind === "lost" ? (
            <div className="flex flex-col gap-3">
              <span className="text-[15px] font-semibold">We can&apos;t see this call&apos;s status right now</span>
              <p className="text-[13px] leading-relaxed text-v-muted-2">
                If you&apos;ve hung up, the call shows in History once it&apos;s saved.
              </p>
              <Button variant="outline" size="sm" onClick={backToForm} className="w-fit">
                <RotateCcw className="size-3.5" strokeWidth={1.9} /> Call me again
              </Button>
            </div>
          ) : (
            <div className="flex flex-col gap-3">
              <span className="flex items-center gap-2 text-[15px] font-semibold text-v-danger">
                <AlertTriangle className="size-4" strokeWidth={1.9} /> Couldn&apos;t place the call
              </span>
              <p className="text-[13px] leading-relaxed text-v-muted-2">{stage.message}</p>
              <Button variant="outline" size="sm" onClick={backToForm} className="w-fit">
                <RotateCcw className="size-3.5" strokeWidth={1.9} /> Try again
              </Button>
            </div>
          )}
        </section>

        <PhoneTimeToday phone={phone} />
      </div>

      <div className="flex border-t border-v-line p-5">
        <Button variant="ghost" onClick={onClose} className="w-full justify-center">
          {busy ? "Close (the call keeps going)" : "Close"}
        </Button>
      </div>
    </Sheet>
  );
}

function NumberInput({
  national,
  setNational,
  invalid,
}: {
  national: string;
  setNational: (v: string) => void;
  invalid: boolean;
}) {
  return (
    <div className="flex flex-col gap-1.5">
      <label htmlFor="shared-call-to" className="text-[13.5px] font-semibold">
        Your phone number
      </label>
      <div
        className={`flex items-center gap-2.5 rounded-v-sm border bg-white px-3.5 py-3 ${invalid ? "border-v-danger-line" : "border-v-line-strong"}`}
      >
        <Phone className="size-4 shrink-0 text-v-muted" strokeWidth={1.75} />
        <span className="select-none font-mono text-[15px] text-v-muted-2">+91</span>
        <input
          id="shared-call-to"
          type="tel"
          inputMode="numeric"
          autoComplete="tel-national"
          value={national}
          onChange={(e) => setNational(e.target.value.replace(/\D/g, "").slice(0, 10))}
          placeholder="10-digit mobile number"
          aria-invalid={invalid}
          className="w-full bg-transparent text-[15px] text-v-fg outline-none"
          maxLength={10}
        />
      </div>
      {invalid ? <span className="text-[12px] text-v-danger">Enter a 10-digit Indian mobile number.</span> : null}
    </div>
  );
}

function CallForm({
  national,
  setNational,
  valid,
  placing,
  callerId,
  callMinutes,
  onCall,
}: {
  national: string;
  setNational: (v: string) => void;
  valid: boolean;
  placing: boolean;
  callerId: string | null;
  callMinutes: number;
  onCall: () => void;
}) {
  return (
    <form
      className="flex flex-col gap-3"
      onSubmit={(e) => {
        e.preventDefault();
        onCall();
      }}
    >
      <div className="flex flex-col gap-0.5">
        <span className="text-[15px] font-semibold">Test by phone</span>
        <span className="text-[13px] text-v-muted-2">Enter your number and the agent will call you.</span>
      </div>
      <NumberInput national={national} setNational={setNational} invalid={national.length === 10 && !valid} />
      <Button type="submit" disabled={!valid || placing} className="w-full justify-center">
        {placing ? <Spinner /> : <PhoneCall className="size-4" strokeWidth={1.75} />}
        Call me
      </Button>
      <p className="text-[12.5px] leading-relaxed text-v-muted">
        Calls come from {callerId ?? "the shared sandbox number"} and end after {callMinutes}{" "}
        {callMinutes === 1 ? "minute" : "minutes"}.
      </p>
    </form>
  );
}

function CallEnded({
  call,
  phone,
  transcript,
  transcriptState,
  onShowTranscript,
  onAgain,
}: {
  call: CallLogItem;
  phone: SharedPhone;
  transcript: TranscriptLine[] | null;
  transcriptState: "idle" | "loading" | "missing";
  onShowTranscript: () => void;
  onAgain: () => void;
}) {
  const outcome = endedOutcome(call);
  const minutes = phone.phoneMinutes;
  return (
    <div className="flex flex-col gap-3">
      <span className="text-[16px] font-semibold">
        {outcome.title}
        {outcome.answered ? <span className="font-mono font-normal text-v-muted"> · {formatClock(talkSeconds(call))}</span> : null}
      </span>
      {outcome.answered ? null : (
        <p className="text-[13px] text-v-muted-2">
          {call.end_reason === "LINES_BUSY"
            ? "Lots of people are testing right now. Try again in a minute."
            : "Unanswered calls don't use any phone time."}
        </p>
      )}
      {minutes ? (
        <p className="text-[13px] text-v-muted-2">
          Phone time today: {wholeMinutes(minutes.used)} of {minutes.limit} min.
        </p>
      ) : null}
      <div className="flex flex-wrap gap-2">
        {outcome.answered ? (
          <Button variant="outline" size="sm" onClick={onShowTranscript} disabled={transcriptState === "loading"}>
            {transcriptState === "loading" ? <Spinner light={false} /> : <FileText className="size-3.5" strokeWidth={1.9} />}
            View transcript
          </Button>
        ) : null}
        <Button size="sm" onClick={onAgain}>
          <RotateCcw className="size-3.5" strokeWidth={1.9} /> Call me again
        </Button>
      </div>
      {transcriptState === "missing" ? (
        <p className="text-[12.5px] text-v-muted">
          No transcript yet. It shows up a few seconds after the call is saved; a call where nothing was said has none.
        </p>
      ) : null}
      {transcript ? <PhoneTranscript callId={call.call_id} lines={transcript} /> : null}
    </div>
  );
}

/** What was said on the call, with an English translation to switch to and back. */
function PhoneTranscript({ callId, lines }: { callId: string; lines: TranscriptLine[] }) {
  const { result, loading, error, showing, setShowing, translate } = useTranscriptTranslation<TranscriptLine>();

  function toggle() {
    if (result) setShowing(!showing);
    else void translate(TRANSLATION_LANG, { originalLines: lines, callId, fromParsedLine: (line) => line });
  }

  return (
    <div className="flex flex-col gap-2">
      <button
        type="button"
        onClick={toggle}
        disabled={loading}
        className="flex cursor-pointer items-center gap-1.5 self-end text-xs font-medium text-v-muted hover:text-v-accent disabled:cursor-not-allowed disabled:opacity-60"
      >
        {loading ? <Spinner light={false} /> : <Languages className="size-3.5" strokeWidth={1.75} />}
        {showing ? "Show original" : result ? "Show translation" : "Translate to English"}
      </button>
      {error ? <p className="text-xs text-v-danger">{error}</p> : null}
      <div className="flex max-h-64 flex-col gap-1.5 overflow-y-auto rounded-v-sm bg-v-soft p-3 text-[12.5px] leading-relaxed text-v-fg">
        {(showing && result ? result.lines : lines).map((line, i) => (
          <p key={i}>
            <span className="font-semibold">{line.role === "user" ? "You" : "Agent"}:</span> {line.content}
          </p>
        ))}
      </div>
    </div>
  );
}

function RefusedState({
  refusal,
  phone,
  national,
  setNational,
  valid,
  onRetry,
  onEdit,
  onTestBrowser,
}: {
  refusal: Refusal;
  phone: SharedPhone;
  national: string;
  setNational: (v: string) => void;
  valid: boolean;
  onRetry: () => void;
  onEdit: () => void;
  onTestBrowser?: () => void;
}) {
  if (refusal === "LINES_BUSY") {
    return (
      <div className="flex flex-col gap-2.5">
        <span className="text-[15px] font-semibold">All sandbox lines are busy</span>
        <p className="text-[13px] leading-relaxed text-v-muted-2">
          Lots of people are testing right now. Try again in a minute. This didn&apos;t use any of your phone time.
        </p>
        <Button variant="outline" size="sm" onClick={onRetry} className="w-fit">
          <RotateCcw className="size-3.5" strokeWidth={1.9} /> Try again
        </Button>
      </div>
    );
  }
  if (refusal === "DAILY_LIMIT") {
    const limit = phone.phoneMinutes?.limit;
    return (
      <div className="flex flex-col gap-2.5">
        <span className="text-[15px] font-semibold">
          {limit ? `You've used today's ${minutesLabel(limit)}` : "You've used today's phone time"}
        </span>
        <p className="text-[13px] leading-relaxed text-v-muted-2">
          Phone testing is available again after midnight India time
          {timeUntil(phone.phoneMinutes?.resetsAt) ? ` (${timeUntil(phone.phoneMinutes?.resetsAt)})` : ""}.
          {onTestBrowser ? " You can keep testing in the browser." : ""}
        </p>
        {onTestBrowser ? (
          <Button variant="outline" size="sm" onClick={onTestBrowser} className="w-fit">
            <Laptop className="size-3.5" strokeWidth={1.9} /> Test in browser
          </Button>
        ) : null}
      </div>
    );
  }
  if (refusal === "ALREADY_CALLING") {
    return (
      <div className="flex flex-col gap-2.5">
        <span className="text-[15px] font-semibold">This number is already on a sandbox call</span>
        <p className="text-[13px] leading-relaxed text-v-muted-2">
          Each number gets one sandbox call at a time. Wait for that call to end, then try again.
        </p>
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" size="sm" onClick={onRetry}>
            <RotateCcw className="size-3.5" strokeWidth={1.9} /> Try again
          </Button>
          <Button variant="ghost" size="sm" onClick={onEdit}>
            Use another number
          </Button>
        </div>
      </div>
    );
  }
  // NUMBER_NOT_ALLOWED
  return (
    <form
      className="flex flex-col gap-2.5"
      onSubmit={(e) => {
        e.preventDefault();
        onRetry();
      }}
    >
      <span className="text-[15px] font-semibold">This number can&apos;t be called</span>
      <p className="text-[13px] leading-relaxed text-v-muted-2">
        Enter an Indian mobile number. Each number gets one sandbox call at a time.
      </p>
      <NumberInput national={national} setNational={setNational} invalid={national.length === 10 && !valid} />
      <Button type="submit" size="sm" disabled={!valid} className="w-fit">
        <PhoneCall className="size-3.5" strokeWidth={1.9} /> Call me
      </Button>
    </form>
  );
}
