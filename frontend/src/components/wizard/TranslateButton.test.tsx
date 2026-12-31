import { useState } from "react";
import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { CallDetailsStep } from "@/components/wizard/CallDetailsStep";
import { NameStep } from "@/components/wizard/NameStep";
import { translateMessages } from "@/lib/api/copilot";
import { DEFAULT_FORM, type AgentForm } from "@/lib/wizard-data";

vi.mock("@/lib/api/copilot", () => ({ translateMessages: vi.fn() }));

const translateApi = vi.mocked(translateMessages);
const onNotify = vi.fn();
const LANGUAGES = { hi: "Hindi", kn: "Kannada", multi: "Indian Multilingual" };

/** One wizard step with its form, plus buttons for changes made elsewhere. */
function Wizard({ Step, initial }: { Step: typeof NameStep | typeof CallDetailsStep; initial: Partial<AgentForm> }) {
  const [form, setForm] = useState<AgentForm>({ ...DEFAULT_FORM, ...initial });
  return (
    <>
      <Step
        form={form}
        onChange={(key, value) => setForm((f) => ({ ...f, [key]: value }))}
        languages={LANGUAGES}
        onNotify={onNotify}
      />
      <button onClick={() => setForm((f) => ({ ...f, primaryLang: "kn" }))}>pick Kannada</button>
      <button onClick={() => setForm((f) => ({ ...f, welcome: "Newer greeting" }))}>new greeting</button>
      <output>{JSON.stringify([form.welcome, form.holdPhrases])}</output>
    </>
  );
}

const messages = () => JSON.parse(screen.getByRole("status").textContent!) as [string, string[]];
const button = (name: string) => screen.getByRole("button", { name });
const click = (name: string) => userEvent.click(button(name));

describe("TranslateButton", () => {
  beforeEach(() => vi.resetAllMocks());

  it("translates the greeting into the primary language, says which, and undoes it", async () => {
    translateApi.mockResolvedValue({ translated: ["नमस्ते {{name}}"] });
    render(<Wizard Step={NameStep} initial={{ welcome: "Hello {{name}}" }} />);
    expect(screen.queryByRole("button", { name: "Undo" })).not.toBeInTheDocument();

    await userEvent.hover(button("Translate"));
    expect(screen.getByRole("tooltip")).toHaveTextContent("Translates to Hindi, the agent's primary language.");
    await click("Translate");
    expect(translateApi).toHaveBeenCalledWith(["Hello {{name}}"], "hi");
    expect(messages()[0]).toBe("नमस्ते {{name}}");
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();

    await click("Undo");
    expect(messages()[0]).toBe("Hello {{name}}");
    expect(screen.queryByRole("button", { name: "Undo" })).not.toBeInTheDocument();
  });

  it("never sends the same text twice", async () => {
    translateApi.mockResolvedValueOnce({ translated: ["रुकिए"] }).mockResolvedValueOnce({ translated: ["देखती हूँ"] });
    const { unmount } = render(<Wizard Step={CallDetailsStep} initial={{ holdPhrases: ["Wait"] }} />);
    await click("Translate");

    await click("Translate"); // already translated
    expect(onNotify).toHaveBeenCalledWith("No translation needed", "The text is already in Hindi.");
    await click("Undo"); // back to the original in one step
    expect(messages()[1]).toEqual(["Wait"]);
    await click("Translate");
    expect(messages()[1]).toEqual(["रुकिए"]);
    expect(translateApi).toHaveBeenCalledTimes(1);

    await click("Add phrase"); // only the new phrase is sent
    await userEvent.type(screen.getAllByPlaceholderText("Ek minute dekh rahi hoon")[1], "Let me see");
    await click("Translate");
    expect(translateApi).toHaveBeenLastCalledWith(["Let me see"], "hi");
    expect(messages()[1]).toEqual(["रुकिए", "देखती हूँ"]);

    unmount(); // leaving the step and coming back
    render(<Wizard Step={CallDetailsStep} initial={{ holdPhrases: ["Wait"] }} />);
    await click("Translate");
    expect(translateApi).toHaveBeenCalledTimes(2);
    await click("pick Kannada"); // another language is a new translation
    translateApi.mockResolvedValueOnce({ translated: ["ನಿರೀಕ್ಷಿಸಿ"] });
    await click("Translate");
    expect(translateApi).toHaveBeenLastCalledWith(["रुकिए"], "kn");
  });

  it("doesn't translate when the field's name is clicked", async () => {
    render(<Wizard Step={NameStep} initial={{ welcome: "Hello" }} />);
    await userEvent.click(screen.getByText("Greeting message"));
    expect(translateApi).not.toHaveBeenCalled();
  });

  it("translates hold phrases together, skipping empty ones, and leaves them editable", async () => {
    translateApi.mockResolvedValue({ translated: ["एक मिनट", "देख रही हूँ"] });
    render(<Wizard Step={CallDetailsStep} initial={{ holdPhrases: ["One minute", "", "Checking"] }} />);
    await click("Translate");
    expect(translateApi).toHaveBeenCalledWith(["One minute", "Checking"], "hi");

    await userEvent.type(screen.getByDisplayValue("एक मिनट"), " जी");
    expect(messages()[1]).toEqual(["एक मिनट जी", "", "देख रही हूँ"]);
    await click("Undo");
    expect(messages()[1]).toEqual(["One minute", "", "Checking"]);
  });

  it("stops offering undo once a phrase is added, which undoing would lose", async () => {
    translateApi.mockResolvedValue({ translated: ["एक क्षण"] });
    render(<Wizard Step={CallDetailsStep} initial={{ holdPhrases: ["One moment"] }} />);
    await click("Translate");
    await userEvent.click(button("Remove phrase"));
    await click("Add phrase"); // as many phrases as before, but not the same ones
    expect(screen.queryByRole("button", { name: "Undo" })).not.toBeInTheDocument();
  });

  it("shares a request that is still running when the step is reopened", async () => {
    let finish!: (value: { translated: string[] }) => void;
    translateApi.mockReturnValue(new Promise((resolve) => (finish = resolve)));
    const { unmount } = render(<Wizard Step={NameStep} initial={{ welcome: "Welcome back" }} />);
    await click("Translate");
    unmount();
    render(<Wizard Step={NameStep} initial={{ welcome: "Welcome back" }} />);
    await click("Translate");
    await act(async () => finish({ translated: ["फिर स्वागत है"] }));
    expect(messages()[0]).toBe("फिर स्वागत है");
    expect(translateApi).toHaveBeenCalledTimes(1);
  });

  it("can be tried again after a failure", async () => {
    translateApi.mockRejectedValueOnce(new Error("Busy")).mockResolvedValueOnce({ translated: ["शुभ दिन"] });
    render(<Wizard Step={NameStep} initial={{ welcome: "Good day" }} />);
    await click("Translate");
    await click("Translate");
    expect(messages()[0]).toBe("शुभ दिन");
  });

  it.each([[Array.from({ length: 21 }, (_, i) => `Phrase ${i}`)], [["a".repeat(1001)]]])(
    "explains the limits instead of sending too much",
    async (holdPhrases) => {
      render(<Wizard Step={CallDetailsStep} initial={{ holdPhrases }} />);
      await click("Translate");
      expect(translateApi).not.toHaveBeenCalled();
      expect(onNotify).toHaveBeenCalledWith("Translation limit exceeded", expect.stringContaining("20 messages"));
    },
  );

  it("keeps the text and says why when it fails", async () => {
    translateApi.mockRejectedValue(new Error("Try again in a minute."));
    render(<Wizard Step={NameStep} initial={{ welcome: "Hello" }} />);
    await click("Translate");
    expect(messages()[0]).toBe("Hello");
    expect(onNotify).toHaveBeenCalledWith("Couldn't translate the text", "Try again in a minute.");
  });

  it.each(["new greeting", "pick Kannada"])("drops a late translation after: %s", async (change) => {
    let finish!: (value: { translated: string[] }) => void;
    translateApi.mockReturnValue(new Promise((resolve) => (finish = resolve)));
    render(<Wizard Step={NameStep} initial={{ welcome: `Hello, ${change}` }} />);
    await click("Translate");
    expect(button("Translating…")).toBeDisabled();
    await click(change);
    const before = messages();
    await act(async () => finish({ translated: ["नमस्ते"] }));
    expect(messages()).toEqual(before);
    expect(onNotify).toHaveBeenCalledWith("Translation not applied", expect.any(String));
  });

  it("needs a message and a language to translate into", () => {
    const { unmount } = render(<Wizard Step={NameStep} initial={{ welcome: " " }} />);
    expect(button("Translate")).toBeDisabled();
    unmount();
    render(<Wizard Step={NameStep} initial={{ primaryLang: "multi" }} />);
    expect(screen.queryByRole("button", { name: "Translate" })).not.toBeInTheDocument();
  });
});
