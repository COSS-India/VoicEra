import { describe, expect, it } from "vitest";
import { auditDateRangeError, auditRangeBounds, earliestAuditFrom, latestAuditTo } from "@/lib/audit-filters";

// Midday local time on 3 Dec 2026.
const NOW = new Date(2026, 11, 3, 12, 0, 0);
const TOO_LONG = "The date range can't be longer than 366 days.";

/** Runs `fn` with the process time zone set to `tz`, then restores it. */
function inTimeZone(tz: string, fn: () => void) {
  const original = process.env.TZ;
  process.env.TZ = tz;
  try {
    fn();
  } finally {
    if (original === undefined) delete process.env.TZ;
    else process.env.TZ = original;
  }
}

describe("auditDateRangeError", () => {
  it("accepts empty and valid ranges", () => {
    expect(auditDateRangeError("", "", NOW)).toBe("");
    expect(auditDateRangeError("2026-11-01", "", NOW)).toBe("");
    expect(auditDateRangeError("", "2026-11-01", NOW)).toBe("");
    expect(auditDateRangeError("2026-11-01", "2026-11-30", NOW)).toBe("");
    expect(auditDateRangeError("2026-12-03", "2026-12-03", NOW)).toBe("");
  });

  it("rejects future dates", () => {
    expect(auditDateRangeError("2026-12-30", "", NOW)).toBe("From date can't be in the future.");
    expect(auditDateRangeError("", "2026-12-04", NOW)).toBe("To date can't be in the future.");
  });

  it("rejects years the date parser can't read", () => {
    expect(auditDateRangeError("10000-01-01", "", NOW)).toBe("Enter a valid From date.");
    expect(auditDateRangeError("", "10000-01-01", NOW)).toBe("Enter a valid To date.");
  });

  it("rejects a From date later than the To date", () => {
    expect(auditDateRangeError("2026-11-20", "2026-11-10", NOW)).toBe("From date can't be later than To date.");
  });

  it("allows at most 366 days, counting an empty To date as now", () => {
    expect(auditDateRangeError("2025-12-03", "", NOW)).toBe("");
    expect(auditDateRangeError("2025-12-02", "", NOW)).toBe(TOO_LONG);
    expect(auditDateRangeError("2024-01-01", "2024-12-31", NOW)).toBe("");
    expect(auditDateRangeError("2024-01-01", "2025-01-01", NOW)).toBe(TOO_LONG);
  });

  it("rejects ranges that start before the Unix epoch", () => {
    const message = "Enter a valid date range.";
    expect(auditDateRangeError("1969-12-31", "1970-01-10", NOW)).toBe(message);
    // An empty From date starts 30 days before To.
    expect(auditDateRangeError("", "1970-01-15", NOW)).toBe(message);
  });

  it("measures real elapsed time across a DST change, as the API does", () => {
    inTimeZone("Europe/Berlin", () => {
      // 365 calendar days, but CEST -> CET adds an hour: 366d 0h59m elapsed.
      expect(auditDateRangeError("2024-10-26", "2025-10-26", NOW)).toBe(TOO_LONG);
    });
  });
});

describe("latestAuditTo / earliestAuditFrom", () => {
  it("allow 365 calendar days between From and To", () => {
    expect(latestAuditTo("2024-01-01", NOW)).toBe("2024-12-31");
    expect(earliestAuditFrom("2024-12-31", NOW)).toBe("2024-01-01");
  });

  it("never offer a To date after today", () => {
    expect(latestAuditTo("2026-06-01", NOW)).toBe("2026-12-03");
  });

  it("give up a day when a DST change makes 365 days too long", () => {
    inTimeZone("Europe/Berlin", () => {
      expect(latestAuditTo("2024-10-26", NOW)).toBe("2025-10-25");
      expect(earliestAuditFrom("2025-10-26", NOW)).toBe("2024-10-27");
    });
  });

  it("return nothing for an empty or invalid date", () => {
    expect(latestAuditTo("", NOW)).toBe("");
    expect(earliestAuditFrom("10000-01-01", NOW)).toBe("");
  });
});

describe("auditRangeBounds", () => {
  it("covers the whole To day, including its last millisecond", () => {
    const { from, to } = auditRangeBounds("2026-11-01", "2026-11-30");
    expect(from).toEqual(new Date(2026, 10, 1, 0, 0, 0, 0));
    expect(to).toEqual(new Date(2026, 10, 30, 23, 59, 59, 999));
    expect(auditRangeBounds("", "")).toEqual({ from: undefined, to: undefined });
  });
});
