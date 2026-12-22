import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { History } from "@/components/dashboard/History";
import type { CallLogItem } from "@/lib/api-types";

const { CALLS } = vi.hoisted(() => ({ CALLS: [
  {
    call_id: "c-out",
    org_id: "org-1",
    agent_id: "a1",
    agent_name: "Citizen helpline",
    call_type: "outbound",
    status: "completed",
    call_response: "answered",
    to_number: "+91 ******6633",
    from_number: "+918045678901",
    start_time_utc: "2026-12-21T18:00:00+00:00",
    created_at: "2026-12-21T18:00:00+00:00",
    duration: 64,
  },
  {
    call_id: "c-web",
    org_id: "org-1",
    agent_id: "a1",
    agent_name: "Citizen helpline",
    call_type: "web",
    status: "completed",
    call_response: "answered",
    to_number: "agent",
    from_number: "browser",
    start_time_utc: "2026-12-21T12:00:00+00:00",
    created_at: "2026-12-21T12:00:00+00:00",
    duration: 30,
  },
] as unknown as CallLogItem[] }));

vi.mock("next/navigation", () => ({ useSearchParams: () => new URLSearchParams() }));
vi.mock("@/components/AuthProvider", () => ({ useAuth: () => ({ session: { orgId: "org-1", orgName: "Org", email: "a@b.c" } }) }));
vi.mock("@/components/PermissionsProvider", () => ({ usePermissions: () => ({ can: () => true }) }));
vi.mock("@/lib/api-client", () => ({ listAgents: vi.fn().mockResolvedValue([]) }));
vi.mock("@/lib/api/campaigns", () => ({ listCampaigns: vi.fn().mockResolvedValue([]) }));
vi.mock("@/lib/api/calls", () => ({
  getCall: vi.fn(),
  listAllOrgCalls: vi.fn().mockResolvedValue([]),
  listOrgCalls: vi.fn().mockResolvedValue({ calls: CALLS, total: 2, offset: 0, limit: 20 }),
  fetchCallTranscriptText: vi.fn(),
}));

describe("History table", () => {
  it("shows To over From and the date over the time, so it fits a laptop screen", async () => {
    render(<History onNotify={() => {}} />);
    const table = (await screen.findByText("To / From")).closest("table")!;
    await within(table).findByText("+91 ******6633");
    const [outbound, web] = within(table).getAllByRole("row").slice(1);

    const numbers = within(outbound).getByText("+91 ******6633").parentElement!;
    expect(numbers).toHaveTextContent("+91 ******6633+918045678901");
    expect(within(outbound).getByText("21 Dec 2026")).toBeInTheDocument();
    expect(within(outbound).getByText(/^\d{1,2}:\d{2}\s?(am|pm)$/i)).toBeInTheDocument();
    // A browser call has no numbers: one dash, not a pair.
    expect(within(web).getAllByRole("cell")[3]).toHaveTextContent(/^–$/);
  });
});
