import { dateFromInput } from "@/lib/history-filters";

/**
 * Mirrors `event_filter` in apps/api/app/routers/events.py so invalid ranges
 * are caught before the request. The API stays the authority.
 */
const DAY_MS = 24 * 60 * 60 * 1000;
/** `DEFAULT_RANGE`: an empty From date means this long before To. */
const DEFAULT_RANGE_MS = 30 * DAY_MS;
/** `MAX_RANGE`. */
export const AUDIT_MAX_RANGE_DAYS = 366;
/** `EARLIEST`: event ids are ObjectIds, which start at the Unix epoch. */
const EARLIEST_MS = 0;

/** Inclusive API bounds for local YYYY-MM-DD inputs ("" when empty). */
export function auditRangeBounds(from: string, to: string): { from?: Date; to?: Date } {
  return {
    from: (from && dateFromInput(from)) || undefined,
    to: (to && dateFromInput(to, true)) || undefined,
  };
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
  const end = Math.min(bounds.to?.getTime() ?? Infinity, now.getTime());
  const start = bounds.from?.getTime() ?? end - DEFAULT_RANGE_MS;
  if (start < EARLIEST_MS) return "Enter a valid date range.";
  if (start > end) return "From date can't be later than To date.";
  if (end - start > AUDIT_MAX_RANGE_DAYS * DAY_MS) {
    return `The date range can't be longer than ${AUDIT_MAX_RANGE_DAYS} days.`;
  }
  return "";
}
