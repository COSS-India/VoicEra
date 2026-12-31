import { useState } from "react";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { VoiceIdInput, VoiceSelect } from "@/components/wizard/VoicePreview";
import { ApiError, previewTts } from "@/lib/api-client";
import type { WizardCatalogs } from "@/lib/use-wizard-catalogs";

vi.mock("@/lib/api-client", async (original) => ({
  ...(await original<typeof import("@/lib/api-client")>()),
  getPreviewLimits: vi.fn(async () => ({ max_chars: 30 })),
  previewTts: vi.fn(),
}));
const preview = vi.mocked(previewTts);

const pause = vi.fn();
class FakeAudio {
  onplay?: () => void;
  onpause?: () => void;
  play = async () => this.onplay?.();
  pause = () => {
    pause();
    this.onpause?.();
  };
}

const CATALOGS = {
  languages: { en: "English" },
  ttsSettings: {
    provider: "maya2_native",
    capabilities: { "maya2-native": { languages: { en: "en" }, settings: {} } },
    fields: { model: { examples: ["maya2-native"], default: "maya2-native" }, voice: {}, language: {} },
  },
} as unknown as WizardCatalogs;

function Harness({ byId = false, welcome = "Hello there. How can I help you today?" }: { byId?: boolean; welcome?: string }) {
  const [voice, setVoice] = useState("Ahana");
  const props = {
    value: { ttsProvider: "maya2_native", ttsModel: "maya2-native", ttsExtra: {}, voice, langs: ["en"] },
    catalogs: CATALOGS,
    onChange: setVoice,
    welcome,
  };
  return byId ? (
    <label>
      Voice ID
      <VoiceIdInput {...props} placeholder="Voice id" />
    </label>
  ) : (
    <VoiceSelect {...props} voices={["Ahana", "Nakul"].map((id) => ({ id, name: id }))} />
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.stubGlobal("Audio", FakeAudio);
  preview.mockResolvedValue(new Blob(["wav"]));
});

describe("voice previews", () => {
  it("plays the start of the greeting in any listed voice, keeping the selection", async () => {
    render(<Harness />);
    await userEvent.click(screen.getByRole("button", { name: "Ahana" }));
    await userEvent.click(screen.getByRole("button", { name: "Play Nakul" }));
    expect(await screen.findByRole("button", { name: "Stop Nakul" })).toBeInTheDocument();
    expect(preview).toHaveBeenCalledTimes(1);
    expect(preview.mock.calls[0]![0]).toMatchObject({
      language: "en",
      text: "Hello there.", // the whole greeting is over the 30 character limit
      tts_config: { provider: "maya2_native", voice: "Nakul" },
    });
    expect(screen.getAllByRole("button", { name: "Play Ahana" }).length).toBeGreaterThan(0);

    await userEvent.click(screen.getByRole("button", { name: "Stop Nakul" }));
    expect(await screen.findByRole("button", { name: "Play Nakul" })).toBeInTheDocument();
  });

  it("plays a voice id typed by hand, and stops when the id changes", async () => {
    render(<Harness byId />);
    const input = screen.getByRole("textbox", { name: "Voice ID" });
    await userEvent.click(screen.getByText("Voice ID"));
    expect(preview).not.toHaveBeenCalled();
    expect(input).toHaveFocus();

    await userEvent.click(screen.getByRole("button", { name: "Play Ahana" }));
    await screen.findByRole("button", { name: "Stop Ahana" });
    pause.mockClear();
    await userEvent.type(input, "2");
    expect(pause).toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Play Ahana2" })).toBeEnabled();

    await userEvent.clear(input);
    expect(screen.getByRole("button", { name: /^Play/ })).toBeDisabled();
  });

  it("explains a failed preview without the provider's own message", async () => {
    preview.mockRejectedValue(new ApiError("raw vendor text", 409, "not_configured"));
    render(<Harness byId />);
    await userEvent.click(screen.getByRole("button", { name: "Play Ahana" }));
    expect(await screen.findByText("Connect this provider first, or check its credentials.")).toBeInTheDocument();
    expect(screen.queryByText(/raw vendor text/)).not.toBeInTheDocument();
  });

  it("asks for a greeting when there is nothing to speak", async () => {
    render(<Harness byId welcome="{{name}}" />);
    expect(screen.getByText("Add a greeting on the Agent step to preview voices.")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("button", { name: "Play Ahana" })).toBeDisabled());
  });
});
