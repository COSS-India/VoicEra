"use client";

/**
 * The sandbox's shared phone number, as the console sees it.
 *
 * On the sandbox, VoicEra places phone calls for workspaces that haven't
 * connected telephony of their own: every agent calls out from one shared
 * number (apps/api/app/services/shared_telephony.py). This module reads what
 * the API already exposes and mirrors its rules, so the screens never promise
 * more than the backend does:
 *
 * - on/off and the (masked) number: GET /try/catalogue `phone.workspace_*`,
 *   together with GET /sandbox/limits `enabled` (the backend needs both);
 * - today's phone time, call length and campaign caps: GET /sandbox/limits;
 * - which agents use it: any agent whose workspace hasn't connected the agent's
 *   own telephony provider (outbound_call_service.uses_shared_number).
 */

import { useCallback, useEffect, useState } from "react";
import { listConfiguredProviders } from "@/lib/api-client";
import { ApiError } from "@/lib/api/http";
import { getSandboxLimits } from "@/lib/api/sandbox";
import { getTryCatalogue } from "@/lib/api/try-agent";
import type { AgentApiResponse, CallLogItem, CampaignApiResponse, CampaignRunItem } from "@/lib/api-types";

export interface PhoneMinutes {
  limit: number;
  used: number;
  /** Next reset (midnight India time), ISO. */
  resetsAt: string | null;
}

export interface SharedPhone {
  /** Shared-number calls are on for this workspace. */
  enabled: boolean;
  /** The sandbox's limits apply (phone time, campaign caps), shared number or not. */
  sandboxLimits: boolean;
  /** The shared number, masked by the API (e.g. "+91 ******3210"). */
  callerId: string | null;
  phoneMinutes: PhoneMinutes | null;
  /** A call ends on its own at this length. */
  callMaxSeconds: number | null;
  /** Numbers a sandbox campaign can call. */
  campaignMaxNumbers: number | null;
  /** Campaigns that can run at once in a workspace. */
  campaignsAtOnce: number | null;
  /** Telephony providers this workspace connected itself (their agents use their own numbers). */
  ownProviders: ReadonlySet<string>;
}

export const SHARED_PHONE_OFF: SharedPhone = {
  enabled: false,
  sandboxLimits: false,
  callerId: null,
  phoneMinutes: null,
  callMaxSeconds: null,
  campaignMaxNumbers: null,
  campaignsAtOnce: null,
  ownProviders: new Set(),
};

export async function loadSharedPhone(): Promise<SharedPhone> {
  const [catalogue, limits, own] = await Promise.allSettled([
    getTryCatalogue(),
    getSandboxLimits(),
    listConfiguredProviders(),
  ]);
  const phone = catalogue.status === "fulfilled" ? catalogue.value.phone : undefined;
  const lim = limits.status === "fulfilled" ? limits.value : undefined;
  // Sandbox limits (phone time, campaign caps) apply whenever they're on, shared
  // number or not; the shared number itself needs both.
  if (!lim?.enabled) return SHARED_PHONE_OFF;
  const enabled = Boolean(phone?.workspace_available);
  return {
    enabled,
    sandboxLimits: true,
    callerId: enabled ? (phone?.workspace_caller_id ?? null) : null,
    phoneMinutes: lim.phone_minutes
      ? { limit: lim.phone_minutes.limit, used: lim.phone_minutes.used, resetsAt: lim.phone_minutes.resets_at ?? null }
      : null,
    callMaxSeconds: lim.call_max_seconds ?? null,
    campaignMaxNumbers: lim.campaigns?.max_numbers ?? null,
    campaignsAtOnce: lim.campaigns?.limit ?? null,
    ownProviders: new Set(own.status === "fulfilled" ? own.value.map((p) => p.toLowerCase()) : []),
  };
}

/** The shared number for this workspace; `refresh` re-reads today's phone time. */
export function useSharedPhone(): { phone: SharedPhone; loading: boolean; refresh: () => Promise<void> } {
  const [phone, setPhone] = useState<SharedPhone>(SHARED_PHONE_OFF);
  const [loading, setLoading] = useState(true);

  const refresh = useCallback(async () => {
    try {
      setPhone(await loadSharedPhone());
    } catch {
      setPhone(SHARED_PHONE_OFF);
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    loadSharedPhone()
      .then((p) => {
        if (!cancelled) setPhone(p);
      })
      .catch(() => {
        if (!cancelled) setPhone(SHARED_PHONE_OFF);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return { phone, loading, refresh };
}

/** The agent is a telephony agent on a provider the workspace connected itself. */
export function hasOwnTelephony(agent: AgentApiResponse | undefined, ownProviders: ReadonlySet<string>): boolean {
  if (!agent || agent.agent_category !== "telephony") return false;
  const provider = String((agent.telephony as { provider?: string } | undefined)?.provider ?? "").trim().toLowerCase();
  return Boolean(provider) && ownProviders.has(provider);
}

/** A phone call with this agent goes out on the shared number. */
export function usesSharedNumber(phone: SharedPhone, agent: AgentApiResponse | undefined): boolean {
  return phone.enabled && Boolean(agent) && !hasOwnTelephony(agent, phone.ownProviders);
}

// --- a call's progress ---------------------------------------------------------------------

export type CallPhase = "ringing" | "in_call" | "ended";

/** Outbound phone calls stay "ringing" until they end; picking up only sets answered_at_utc. */
export function callPhase(call: Pick<CallLogItem, "status" | "answered_at_utc" | "end_time_utc">): CallPhase {
  if (call.end_time_utc || call.status === "completed" || call.status === "failed") return "ended";
  if (call.answered_at_utc) return "in_call";
  return "ringing";
}

function parseTime(value: string | null | undefined): number | null {
  if (!value) return null;
  // The API's UTC timestamps may come without a zone; read them as UTC.
  const iso = /[zZ]|[+-]\d\d:?\d\d$/.test(value) ? value : `${value}Z`;
  const ms = Date.parse(iso);
  return Number.isNaN(ms) ? null : ms;
}

/** Seconds talked: from pick-up to hang-up (or now). When the pick-up time isn't
 * recorded but the call was answered, the carrier's reported duration. */
export function talkSeconds(
  call: { answered_at_utc?: string | null; end_time_utc?: string | null; duration?: number | null; call_response?: string | null },
  nowMs: number = Date.now(),
): number {
  if (call.call_response === "voicemail") return 0;
  const answered = parseTime(call.answered_at_utc);
  if (answered === null) {
    return call.call_response === "answered" && call.duration ? Math.max(0, Math.round(call.duration)) : 0;
  }
  const end = parseTime(call.end_time_utc) ?? nowMs;
  return Math.max(0, Math.round((end - answered) / 1000));
}

/** 75 → "1:15". */
export function formatClock(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

/** How a finished call went, in a few words. */
export function endedOutcome(
  call: Pick<CallLogItem, "call_response" | "answered_at_utc" | "end_reason" | "status">,
): { title: string; answered: boolean } {
  // The carrier reports voicemail as a pick-up, so check it first.
  if (call.call_response === "voicemail") return { title: "Went to voicemail", answered: false };
  if (call.answered_at_utc || call.call_response === "answered") return { title: "Call ended", answered: true };
  if (call.end_reason === "LINES_BUSY") return { title: "All sandbox lines are busy", answered: false };
  switch (call.call_response) {
    case "no_answer":
      return { title: "No answer", answered: false };
    case "busy":
      return { title: "The line was busy", answered: false };
    case "cancelled":
      return { title: "The call was cancelled", answered: false };
    default:
      return { title: "The call didn't go through", answered: false };
  }
}

// --- refusals -------------------------------------------------------------------------------

export type Refusal = "NUMBER_NOT_ALLOWED" | "ALREADY_CALLING" | "DAILY_LIMIT" | "LINES_BUSY";

const REFUSALS: readonly Refusal[] = ["NUMBER_NOT_ALLOWED", "ALREADY_CALLING", "DAILY_LIMIT", "LINES_BUSY"];

/** The shared-number refusal behind an API error, if it is one. */
export function refusalOf(err: unknown): Refusal | null {
  if (err instanceof ApiError && err.status === 409 && err.code && (REFUSALS as readonly string[]).includes(err.code)) {
    return err.code as Refusal;
  }
  return null;
}

/** Indian mobile, as the backend accepts it: 10 digits starting 6–9. */
export function isIndianMobile(nationalDigits: string): boolean {
  return /^[6-9]\d{9}$/.test(nationalDigits);
}

// --- time ------------------------------------------------------------------------------------

/** "in 9h 12min" until an ISO time, or "" once passed. */
export function timeUntil(iso: string | null | undefined, nowMs: number = Date.now()): string {
  const at = parseTime(iso ?? null);
  if (at === null) return "";
  const minutes = Math.max(0, Math.round((at - nowMs) / 60000));
  if (minutes <= 0) return "";
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  return h > 0 ? `in ${h}h ${m}min` : `in ${m}min`;
}

/** 12.4 → 12, 0.9 → 1. Phone time is shown in whole minutes, to the nearest minute. */
export function wholeMinutes(value: number): number {
  return Math.max(0, Math.round(value));
}

/** 1 → "1 minute", 60 → "60 minutes". */
export function minutesLabel(n: number): string {
  return `${n} ${n === 1 ? "minute" : "minutes"}`;
}

// --- campaigns -------------------------------------------------------------------------------

/** The sandbox paused this campaign because today's phone time ran out. */
export function pausedForToday(c: Pick<CampaignApiResponse, "state" | "paused_reason">): boolean {
  return c.state === "paused" && c.paused_reason === "sandbox_daily_limit";
}

/** A campaign call's status, as people read it. */
export function runStatus(run: CampaignRunItem): { label: string; tone: "neutral" | "accent" | "live" | "warn" | "danger" } {
  const ended = Boolean(run.end_time_utc) || run.status === "completed" || run.status === "failed";
  if (!ended) {
    if (run.answered_at_utc) return { label: "In call", tone: "live" };
    if (run.status === "ringing") return { label: "Ringing", tone: "accent" };
    return { label: "Starting", tone: "neutral" };
  }
  if (run.call_response === "voicemail") return { label: "Voicemail", tone: "warn" };
  if (run.answered_at_utc || run.call_response === "answered") return { label: "Completed", tone: "neutral" };
  if (run.end_reason === "LINES_BUSY") return { label: "Lines busy", tone: "warn" };
  switch (run.call_response) {
    case "no_answer":
      return { label: "No answer", tone: "warn" };
    case "busy":
      return { label: "Busy", tone: "warn" };
    case "cancelled":
      return { label: "Cancelled", tone: "neutral" };
    default:
      return { label: "Didn't go through", tone: "danger" };
  }
}
