import { describe, expect, it } from "vitest";
import type { CallLogItem, CampaignRunItem } from "@/lib/api-types";
import { callStatus, callStatusLabel } from "@/lib/format";
import { buildHistoryListQuery, filterAndSortCalls } from "@/lib/history-filters";
import { endedOutcome, runStatus, talkSeconds } from "@/lib/shared-phone";

// The carrier stamps a pick-up when voicemail answers.
const VOICEMAIL = {
  call_id: "vm",
  call_type: "outbound",
  status: "completed",
  call_response: "voicemail",
  answered_at_utc: "2026-12-29T05:43:09+00:00",
  end_time_utc: "2026-12-29T05:43:20+00:00",
  duration: null,
} as unknown as CallLogItem;
const ANSWERED = { ...VOICEMAIL, call_id: "ok", call_response: "answered" } as CallLogItem;
const MISSED = { ...VOICEMAIL, call_id: "missed", call_response: "no_answer", answered_at_utc: null } as CallLogItem;

const filters = { range: null, type: "all", agentId: "", campaignScope: { mode: "all" } } as const;

describe("calls nobody answered", () => {
  it("show why instead of completed", () => {
    expect([VOICEMAIL, MISSED, ANSWERED].map(callStatus)).toEqual(["voicemail", "no_answer", "completed"]);
    expect(callStatus({ status: "completed", call_response: "pending" })).toBe("completed");
    expect(callStatus({ status: "ringing", call_response: "pending" })).toBe("ringing");
    expect(callStatusLabel(MISSED)).toBe("no answer");
  });

  it("show voicemail with no talk time", () => {
    expect(endedOutcome(VOICEMAIL)).toEqual({ title: "Went to voicemail", answered: false });
    expect(runStatus(VOICEMAIL as unknown as CampaignRunItem).label).toBe("Voicemail");
    expect(talkSeconds(VOICEMAIL)).toBe(0);
    expect(talkSeconds(ANSWERED)).toBe(11);
  });

  it("are filtered by the status they show", () => {
    const query = (status: string) => {
      const { status: s, call_response } = buildHistoryListQuery({ ...filters, status });
      return { status: s, call_response };
    };
    expect(query("completed")).toEqual({ status: "completed", call_response: "answered" });
    expect(query("voicemail")).toEqual({ status: undefined, call_response: "voicemail" });
    expect(query("cancelled")).toEqual({ status: undefined, call_response: "cancelled" });
    expect(query("ringing")).toEqual({ status: "ringing", call_response: undefined });

    const shown = (status: string) =>
      filterAndSortCalls([VOICEMAIL, MISSED, ANSWERED], { ...filters, status }).map((c) => c.call_id);
    expect(shown("completed")).toEqual(["ok"]);
    expect(shown("no_answer")).toEqual(["missed"]);
  });
});
