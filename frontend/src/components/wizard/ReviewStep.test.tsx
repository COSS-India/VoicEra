import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ReviewStep } from "@/components/wizard/ReviewStep";
import { DEFAULT_FORM, type AgentForm } from "@/lib/wizard-data";
import type { WizardCatalogs } from "@/lib/use-wizard-catalogs";
import type { AgentApiResponse } from "@/lib/api-types";

vi.mock("@/components/call/BrowserCallSession", () => ({
  BrowserCallSession: () => <div data-testid="browser-call-session" />,
}));

vi.mock("@/components/AuthProvider", () => ({
  useAuth: () => ({ session: { orgId: "org-1" } }),
}));

// On this instance test calls need the calls:test permission; grant it here.
vi.mock("@/components/PermissionsProvider", () => ({
  usePermissions: () => ({ me: null, loaded: true, can: () => true, refresh: () => {} }),
}));

vi.mock("@/lib/api-client", () => ({
  createAgent: vi.fn(),
  updateAgent: vi.fn(),
}));

const catalogs = {
  languages: {},
  availableLanguages: {},
  languagesLoading: false,
  sttProviders: {},
  ttsProviders: {},
  llmProviders: {},
  telephonyProviders: { plivo: { provider: "plivo", name: "Plivo" } },
  sttSettings: null,
  ttsSettings: null,
  llmSettings: null,
  loading: false,
  error: "",
  langsChanged: false,
} as unknown as WizardCatalogs;

function renderReview(
  delivery: string,
  savedCategory: AgentApiResponse["agent_category"] | null,
  agentId: string | null = "agent-1",
) {
  const form: AgentForm = { ...DEFAULT_FORM, name: "Test agent", delivery };
  return render(
    <ReviewStep
      form={form}
      catalogs={catalogs}
      onChange={vi.fn()}
      agentId={agentId}
      savedCategory={savedCategory}
      onAgentSaved={vi.fn()}
    />,
  );
}

describe("ReviewStep — test call by delivery type", () => {
  it("shows the browser test call for a saved WebSocket agent", () => {
    renderReview("", "websocket");
    expect(screen.getByTestId("browser-call-session")).toBeTruthy();
    expect(screen.queryByText("Phone test call")).toBeNull();
  });

  it("hides the browser test call for a saved telephony agent", () => {
    renderReview("plivo", "telephony");
    expect(screen.queryByTestId("browser-call-session")).toBeNull();
    expect(screen.getByText("Phone test call")).toBeTruthy();
    expect(screen.getByText(/through Plivo/)).toBeTruthy();
  });

  it("shows the telephony note before the agent is created", () => {
    renderReview("plivo", null, null);
    expect(screen.queryByTestId("browser-call-session")).toBeNull();
    expect(screen.getByText(/After you create it, link a phone number/)).toBeTruthy();
  });

  it("follows the saved category, not unsaved form edits", () => {
    // Saved as telephony, switched to WebSocket in the form but not saved yet:
    // the runtime still treats it as telephony, so no browser call.
    renderReview("", "telephony");
    expect(screen.queryByTestId("browser-call-session")).toBeNull();
    expect(screen.getByText(/Click Save changes to apply it/)).toBeTruthy();
  });
});
