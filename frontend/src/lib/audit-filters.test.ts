import { afterEach, describe, expect, it } from "vitest";
import { auditDateRangeError, auditRangeBounds } from "@/lib/audit-filters";

// Midday local time on 3 Dec 2026.
const NOW = new Date(2026, 11, 3, 12, 0, 0);
const TOO_LONG = "The date range can't be longer than 366 days.";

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

  describe("across a DST change", () => {
    const originalTz = process.env.TZ;
    afterEach(() => {
      process.env.TZ = originalTz;
    });

    it("measures real elapsed time, as the API does", () => {
      process.env.TZ = "Europe/Berlin";
      // 365 calendar days, but CEST -> CET adds an hour: 366d 0h59m elapsed.
      expect(auditDateRangeError("2024-10-26", "2025-10-26", NOW)).toBe(TOO_LONG);
    });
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
