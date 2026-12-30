import type { CallLogItem, CallType } from "@/lib/api-types";
import type { CallListQuery } from "@/lib/api/calls";
import { callStatus } from "@/lib/format";

export type DatePreset = "all" | "today" | "7d" | "30d" | "custom";

/** Dograh-style range: real Date objects with local day bounds. */
export type DateRangeValue = { from: Date | null; to: Date | null };

/** History campaign scope: all calls, one-off only, or a specific campaign. */
export type CampaignScope =
  | { mode: "all" }
  | { mode: "one_off" }
  | { mode: "campaign"; campaignId: string };

export function isoDate(d: Date): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

export function todayIso(): string {
  return isoDate(new Date());
}

/** Parse a YYYY-MM-DD input into a local Date (start or end of that day). */
export function dateFromInput(yyyyMmDd: string, endOfDay = false): Date | null {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(yyyyMmDd)) return null;
  const [y, m, d] = yyyyMmDd.split("-").map(Number);
  return endOfDay
    ? new Date(y, m - 1, d, 23, 59, 59, 999)
    : new Date(y, m - 1, d, 0, 0, 0, 0);
}

export function isCompleteRange(value: DateRangeValue): boolean {
  return Boolean(value.from && value.to && value.to.getTime() >= value.from.getTime());
}

/**
 * Same day-bound logic as dograh `getDatePresetValue` —
 * local midnight → local 23:59:59.999 so re-applying is deterministic.
 */
export function getDatePresetValue(preset: Exclude<DatePreset, "custom" | "all">): DateRangeValue {
  const now = new Date();
  const todayStart = new Date(now.getFullYear(), now.getMonth(), now.getDate(), 0, 0, 0, 0);
  const todayEnd = new Date(now.getFullYear(), now.getMonth(), now.getDate(), 23, 59, 59, 999);

  if (preset === "today") return { from: todayStart, to: todayEnd };

  const from = new Date(todayStart);
  from.setDate(from.getDate() - (preset === "7d" ? 6 : 29));
  return { from, to: todayEnd };
}

export function rangeFromInputs(fromStr: string, toStr: string): DateRangeValue {
  return {
    from: dateFromInput(fromStr, false),
    to: dateFromInput(toStr, true),
  };
}

export function callTimeMs(call: CallLogItem): number {
  const raw = call.start_time_utc || call.created_at;
  if (!raw) return 0;
  const ts = Date.parse(raw);
  return Number.isFinite(ts) ? ts : 0;
}

/** Convert local Date bounds to ISO strings for the CallLogs created_at filter. */
export function rangeToApiBounds(range: DateRangeValue | null): {
  created_after?: string;
  created_before?: string;
} {
  if (!range?.from || !range?.to) return {};
  return {
    created_after: range.from.toISOString(),
    created_before: range.to.toISOString(),
  };
}

export function buildHistoryListQuery(opts: {
  range: DateRangeValue | null;
  type: "all" | CallType;
  status: string;
  agentId: string;
  campaignScope: CampaignScope;
  limit?: number;
  offset?: number;
}): CallListQuery {
  const dates = rangeToApiBounds(opts.range);
  const query: CallListQuery = {
    limit: opts.limit,
    offset: opts.offset,
    ...dates,
  };
  if (opts.type !== "all") query.call_type = opts.type;
  // The API query for each status `callStatus` can return.
  if (["no_answer", "voicemail", "busy", "cancelled", "failed"].includes(opts.status)) query.call_response = opts.status;
  else if (opts.status !== "all") query.status = opts.status;
  if (opts.status === "completed") query.call_response = "answered";
  if (opts.agentId) query.agent_id = opts.agentId;
  if (opts.campaignScope.mode === "one_off") {
    query.exclude_campaign = true;
  } else if (opts.campaignScope.mode === "campaign") {
    query.campaign_id = opts.campaignScope.campaignId;
  }
  return query;
}

function digitsOnly(value: string): string {
  return value.replace(/\D/g, "");
}

/** Partial match on to_number / from_number (ignores formatting). */
export function callMatchesPhoneSearch(call: CallLogItem, query: string): boolean {
  const q = query.trim();
  if (!q) return true;
  const numbers = [call.to_number, call.from_number]
    .filter((n): n is string => Boolean(n))
    .map(String);
  if (numbers.length === 0) return false;

  const qDigits = digitsOnly(q);
  if (qDigits.length >= 2) {
    return numbers.some((n) => digitsOnly(n).includes(qDigits));
  }
  const lower = q.toLowerCase();
  return numbers.some((n) => n.toLowerCase().includes(lower));
}

const CALL_ID_UUID_RE =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** True when the query should resolve a single call by id (exact UUID). */
export function isCallIdSearchQuery(query: string): boolean {
  return CALL_ID_UUID_RE.test(query.trim());
}

export function filterAndSortCalls(
  calls: CallLogItem[],
  opts: {
    range: DateRangeValue | null;
    type: "all" | CallType;
    status: string;
    agentId: string;
    campaignScope?: CampaignScope;
    phoneSearch?: string | null;
  },
): CallLogItem[] {
  const fromMs = opts.range?.from?.getTime() ?? null;
  const toMs = opts.range?.to?.getTime() ?? null;
  const scope = opts.campaignScope ?? { mode: "all" as const };

  const rows = calls.filter((c) => {
    if (opts.type !== "all" && c.call_type !== opts.type) return false;
    if (opts.status !== "all" && callStatus(c) !== opts.status) return false;
    if (opts.agentId && c.agent_id !== opts.agentId) return false;
    if (scope.mode === "one_off" && c.campaign_id) return false;
    if (scope.mode === "campaign" && c.campaign_id !== scope.campaignId) return false;
    if (opts.phoneSearch && !callMatchesPhoneSearch(c, opts.phoneSearch)) return false;
    if (fromMs === null || toMs === null) return true;
    const ts = callTimeMs(c);
    if (!ts) return false;
    return ts >= fromMs && ts <= toMs;
  });

  return rows.sort((a, b) => {
    const diff = callTimeMs(b) - callTimeMs(a);
    return diff !== 0 ? diff : a.call_id.localeCompare(b.call_id);
  });
}
