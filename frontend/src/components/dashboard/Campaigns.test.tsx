import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { Campaigns } from "@/components/dashboard/Campaigns";

const nav = vi.hoisted(() => ({ query: "", replace: vi.fn() }));
const access = vi.hoisted(() => ({ denied: [] as string[] }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: nav.replace }),
  useSearchParams: () => new URLSearchParams(nav.query),
}));
vi.mock("@/components/PermissionsProvider", () => ({
  usePermissions: () => ({ can: (permission: string) => !access.denied.includes(permission) }),
}));
vi.mock("@/lib/api-client", () => ({
  listAgents: vi
    .fn()
    .mockResolvedValue([
      { agent_id: "a1", name: "Helpline", agent_category: "telephony", linked_phone_number: "+918045678901" },
    ]),
  listConfiguredProviders: vi.fn().mockResolvedValue([]),
}));
vi.mock("@/lib/api/sandbox", () => ({ getSandboxLimits: vi.fn().mockResolvedValue({ enabled: false }) }));
vi.mock("@/lib/api/try-agent", () => ({ getTryCatalogue: vi.fn().mockResolvedValue({}) }));
vi.mock("@/lib/api/campaigns", () => ({
  createCampaign: vi.fn().mockResolvedValue({ campaign_id: "c1", name: "Ward 12 drive", state: "created" }),
  listCampaigns: vi.fn().mockResolvedValue([]),
}));
vi.mock("@/lib/api/contact-lists", () => ({
  getUploadRules: vi.fn().mockRejectedValue(new Error("offline")),
  listContactLists: vi.fn().mockResolvedValue([
    { list_id: "l1", name: "Ward 12", size: 3, columns: [], created_at: "2026-12-21T12:00:00+00:00" },
  ]),
}));

describe("Campaigns page tabs", () => {
  beforeEach(() => {
    nav.query = "";
    nav.replace.mockClear();
    access.denied = [];
  });

  it("opens on campaigns and links to the contact lists tab", async () => {
    render(<Campaigns onNotify={() => {}} />);
    expect(await screen.findByText("No campaigns yet")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("tab", { name: "Contact lists" }));
    expect(nav.replace).toHaveBeenCalledWith("/batches?view=lists");
  });

  it("shows the contact lists for ?view=lists", async () => {
    nav.query = "view=lists";
    render(<Campaigns onNotify={() => {}} />);
    expect(await screen.findByText("Ward 12")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Upload list" })).toBeInTheDocument();
    expect(screen.queryByText("No campaigns yet")).not.toBeInTheDocument();
  });

  it("hides contact lists from roles that can't see them", async () => {
    nav.query = "view=lists";
    access.denied = ["lists:read"];
    render(<Campaigns onNotify={() => {}} />);
    expect(await screen.findByText("No campaigns yet")).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Contact lists" })).not.toBeInTheDocument();
  });

  it("closes the new campaign dialog when its link opens the contact lists tab", async () => {
    const { listContactLists } = await import("@/lib/api/contact-lists");
    vi.mocked(listContactLists).mockResolvedValueOnce([]);
    render(<Campaigns onNotify={() => {}} />);
    await userEvent.click(screen.getByRole("button", { name: "+ New campaign" }));
    const link = await screen.findByRole("link", { name: /upload one under Contact lists/ });
    expect(link).toHaveAttribute("href", "/batches?view=lists");

    await userEvent.click(link);
    expect(screen.queryByRole("link", { name: /upload one under Contact lists/ })).not.toBeInTheDocument();
  });

  it("opens the campaigns tab after creating a campaign from the contact lists tab", async () => {
    nav.query = "view=lists";
    render(<Campaigns onNotify={() => {}} />);
    await userEvent.click(screen.getByRole("button", { name: "+ New campaign" }));
    await userEvent.type(screen.getAllByRole("textbox")[0], "Ward 12 drive");
    await userEvent.click((await screen.findByText("Select a contact list…")).closest("button")!);
    await userEvent.click(await screen.findByText("Ward 12 · 3 contacts"));
    await userEvent.click(screen.getByText("Select an agent…").closest("button")!);
    await userEvent.click(await screen.findByText("Helpline"));
    await userEvent.click(screen.getByRole("button", { name: /^Create/ }));

    await vi.waitFor(() => expect(nav.replace).toHaveBeenCalledWith("/batches"));
  });
});
