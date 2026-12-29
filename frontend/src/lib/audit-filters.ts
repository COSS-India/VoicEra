import { dateFromInput, isoDate } from "@/lib/history-filters";

/**
 * Mirrors `event_filter` in apps/api/app/routers/events.py so invalid ranges
 * are caught before the request. The API stays the authority.
 */
const DAY_MS = 24 * 60 * 60 * 1000;
/** `DEFAULT_RANGE`: an empty From date means this long before To. */
const DEFAULT_RANGE_MS = 30 * DAY_MS;
/** `MAX_RANGE`. */
export const AUDIT_MAX_RANGE_DAYS = 366;
const MAX_RANGE_MS = AUDIT_MAX_RANGE_DAYS * DAY_MS;
/** `EARLIEST`: event ids are ObjectIds, which start at the Unix epoch. */
const EARLIEST_MS = 0;

/** Inclusive API bounds for local YYYY-MM-DD inputs ("" when empty). */
export function auditRangeBounds(from: string, to: string): { from?: Date; to?: Date } {
  return {
    from: (from && dateFromInput(from)) || undefined,
    to: (to && dateFromInput(to, true)) || undefined,
  };
}

/** The API's end bound: the end of `to`, capped at now (empty `to` means now). */
function rangeEnd(to: string, now: Date): number {
  const end = to ? dateFromInput(to, true) : null;
  return Math.min(end?.getTime() ?? Infinity, now.getTime());
}

/** Whether the API would reject `from`..`to` as longer than the maximum. */
function isTooLong(from: string, to: string, now: Date): boolean {
  const start = dateFromInput(from);
  return start !== null && rangeEnd(to, now) - start.getTime() > MAX_RANGE_MS;
}

function shiftDays(day: string, days: number): string {
  const d = dateFromInput(day)!;
  d.setDate(d.getDate() + days);
  return isoDate(d);
}

// 365 calendar days apart fits within 366 days of elapsed time, unless a DST
// change adds an hour; then one day fewer does.
const SPAN_DAYS = [AUDIT_MAX_RANGE_DAYS - 1, AUDIT_MAX_RANGE_DAYS - 2];

/** Latest To date (YYYY-MM-DD) allowed with this From date, never after today. "" if From is invalid. */
export function latestAuditTo(from: string, now: Date): string {
  if (!dateFromInput(from)) return "";
  const today = isoDate(now);
  for (const days of SPAN_DAYS) {
    const to = shiftDays(from, days);
    if (to >= today) return today;
    if (!isTooLong(from, to, now)) return to;
  }
  return shiftDays(from, SPAN_DAYS[SPAN_DAYS.length - 1]);
}

/** Earliest From date (YYYY-MM-DD) allowed with this To date. "" if To is invalid. */
export function earliestAuditFrom(to: string, now: Date): string {
  if (!dateFromInput(to)) return "";
  for (const days of SPAN_DAYS) {
    const from = shiftDays(to, -days);
    if (!isTooLong(from, to, now)) return from;
  }
  return shiftDays(to, -SPAN_DAYS[SPAN_DAYS.length - 1]);
}

/**
 * Validates the audit log date filters against the same instants the API
 * receives. Returns a message for the user, or "" when the range is valid.
 */
export function auditDateRangeError(from: string, to: string, now: Date): string {
  const bounds = auditRangeBounds(from, to);
  if (from && !bounds.from) return "Enter a valid From date.";
  if (to && !bounds.to) return "Enter a valid To date.";
  if (bounds.from && bounds.from > now) return "From date can't be in the future.";
  if (to && dateFromInput(to)! > now) return "To date can't be in the future.";

  // Same defaults as the API: To is capped at now, From defaults to 30 days before To.
  const end = rangeEnd(to, now);
  const start = bounds.from?.getTime() ?? end - DEFAULT_RANGE_MS;
  if (start < EARLIEST_MS) return "Enter a valid date range.";
  if (start > end) return "From date can't be later than To date.";
  if (isTooLong(from, to, now)) {
    return `The date range can't be longer than ${AUDIT_MAX_RANGE_DAYS} days.`;
  }
  return "";
}
