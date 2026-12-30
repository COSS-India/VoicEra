import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MotionGlobalConfig } from "framer-motion";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { SharedPhoneTestSheet } from "@/components/dashboard/SharedPhoneTestSheet";
import { fetchCallTranscriptText, translateCallTranscriptViaLlm } from "@/lib/api/calls";
import { SHARED_PHONE_OFF } from "@/lib/shared-phone";
import type { AgentApiResponse } from "@/lib/api-types";

vi.mock("@/lib/api/sandbox", () => ({
  getSandboxLimits: vi.fn(),
  startSandboxTestCall: vi.fn().mockResolvedValue({ call_id: "c1" }),
}));
vi.mock("@/lib/api/calls", () => ({
  fetchCallTranscriptText: vi.fn(),
  getCall: vi.fn().mockResolvedValue({
    call_id: "c1",
    status: "completed",
    call_response: "answered",
    answered_at_utc: "2026-12-30T05:00:00+00:00",
    end_time_utc: "2026-12-30T05:00:30+00:00",
  }),
  translateCallTranscriptViaLlm: vi.fn(),
}));

// The sheet closes mid-animation when a test ends, which fails the run.
MotionGlobalConfig.skipAnimations = true;

const HINDI = `call_id=c1
---
[2026-12-30T05:00:01+00:00] assistant: नमस्ते
[2026-12-30T05:00:04+00:00] user: मुझे मदद चाहिए
[2026-12-30T05:00:08+00:00] assistant: दो विकल्प हैं:
पहला, दूसरा
`;
const button = (name: string) => screen.getByRole("button", { name });

async function openTranscript() {
  render(
    <SharedPhoneTestSheet
      agent={{ agent_id: "a1", name: "Helpline" } as AgentApiResponse}
      phone={{ ...SHARED_PHONE_OFF, enabled: true }}
      onRefreshPhone={vi.fn().mockResolvedValue(undefined)}
      onClose={vi.fn()}
    />,
  );
  await userEvent.type(screen.getByRole("textbox"), "9876543210");
  await userEvent.click(button("Call me"));
  await userEvent.click(await screen.findByRole("button", { name: "View transcript" }));
}

describe("SharedPhoneTestSheet transcript", () => {
  beforeEach(() => {
    vi.mocked(translateCallTranscriptViaLlm).mockReset();
    vi.mocked(fetchCallTranscriptText).mockResolvedValue(HINDI);
  });

  it("translates to English and switches back, paying for one translation", async () => {
    vi.mocked(translateCallTranscriptViaLlm).mockResolvedValue({
      translated_text: "[2026-12-30T05:00:01+00:00] assistant: Hello.\n[2026-12-30T05:00:04+00:00] user: I need help.",
      target_lang: "en",
    });
    await openTranscript();
    expect(await screen.findByText("मुझे मदद चाहिए")).toHaveTextContent("You: मुझे मदद चाहिए");
    expect(screen.getByText("दो विकल्प हैं: पहला, दूसरा")).toBeInTheDocument();
    expect(screen.queryByText(/call_id=/)).not.toBeInTheDocument();

    await userEvent.click(button("Translate to English"));
    expect(translateCallTranscriptViaLlm).toHaveBeenCalledWith("c1", "en");
    expect(await screen.findByText("I need help.")).toBeInTheDocument();

    await userEvent.click(button("Show original"));
    expect(screen.getByText("मुझे मदद चाहिए")).toBeInTheDocument();
    await userEvent.click(button("Show translation"));
    expect(screen.getByText("I need help.")).toBeInTheDocument();
    expect(translateCallTranscriptViaLlm).toHaveBeenCalledTimes(1);
  });

  it("keeps the original and says why when translating fails", async () => {
    vi.mocked(translateCallTranscriptViaLlm).mockRejectedValue(new Error("Too many translations."));
    await openTranscript();
    await userEvent.click(await screen.findByRole("button", { name: "Translate to English" }));
    expect(await screen.findByText("Too many translations.")).toBeInTheDocument();
    expect(screen.getByText("मुझे मदद चाहिए")).toBeInTheDocument();
  });
});
