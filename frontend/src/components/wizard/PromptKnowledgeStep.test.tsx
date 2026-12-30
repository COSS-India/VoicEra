import { useState } from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { PromptKnowledgeStep } from "@/components/wizard/PromptKnowledgeStep";
import { rephraseSystemPrompt } from "@/lib/api/copilot";
import { DEFAULT_FORM, type AgentForm } from "@/lib/wizard-data";

vi.mock("@/lib/api/copilot", () => ({ rephraseSystemPrompt: vi.fn() }));
vi.mock("@/hooks/useKnowledgeBase", () => ({
  useKnowledgeBase: () => ({ documents: [], loading: false, loadError: "", uploading: false, upload: vi.fn() }),
}));

const rephraseApi = vi.mocked(rephraseSystemPrompt);
const onNotify = vi.fn();

/** The step with its form state, plus a plain field on the same prompt to read and edit it. */
function Wizard({ prompt }: { prompt: string }) {
  const [form, setForm] = useState<AgentForm>({ ...DEFAULT_FORM, prompt });
  return (
    <>
      <textarea
        aria-label="prompt"
        value={form.prompt}
        onChange={(e) => setForm((f) => ({ ...f, prompt: e.target.value }))}
      />
      <PromptKnowledgeStep
        form={form}
        onChange={(key, value) => setForm((f) => ({ ...f, [key]: value }))}
        onOpenLibrary={vi.fn()}
        onNotify={onNotify}
      />
    </>
  );
}

const promptField = () => screen.getByLabelText("prompt");
const edit = (prompt: string) => fireEvent.change(promptField(), { target: { value: prompt } });

const button = (name: string) => screen.getByRole("button", { name });

/** A rewrite the test finishes by hand. */
function pendingRewrite() {
  let finish!: (value: { improved: string }) => void;
  rephraseApi.mockReturnValue(new Promise((resolve) => (finish = resolve)));
  return (improved: string) => act(async () => finish({ improved }));
}

describe("Rephrase with AI", () => {
  beforeEach(() => vi.clearAllMocks());

  it("rewrites the prompt in one click and undoes it, even after an edit", async () => {
    rephraseApi.mockResolvedValue({ improved: "# Role\n- You help farmers." });
    render(<Wizard prompt="help farmers" />);
    expect(screen.queryByRole("button", { name: "Undo rephrase" })).not.toBeInTheDocument();

    await userEvent.click(button("Rephrase with AI"));
    expect(rephraseApi).toHaveBeenCalledWith("help farmers");
    expect(promptField()).toHaveValue("# Role\n- You help farmers.");

    edit("# Role\n- You help dairy farmers.");
    await userEvent.click(button("Undo rephrase"));
    expect(promptField()).toHaveValue("help farmers");
    expect(screen.queryByRole("button", { name: "Undo rephrase" })).not.toBeInTheDocument();
  });

  it("undoes repeated rewrites one at a time, back to the user's own text", async () => {
    rephraseApi.mockResolvedValueOnce({ improved: "first" }).mockResolvedValueOnce({ improved: "second" });
    render(<Wizard prompt="help farmers" />);
    await userEvent.click(button("Rephrase with AI"));
    await userEvent.click(button("Rephrase with AI"));
    expect(promptField()).toHaveValue("second");

    await userEvent.click(button("Undo rephrase"));
    expect(promptField()).toHaveValue("first");
    await userEvent.click(button("Undo rephrase"));
    expect(promptField()).toHaveValue("help farmers");
  });

  it("keeps the prompt and says why when it fails", async () => {
    rephraseApi.mockRejectedValue(new Error("Try again shortly."));
    render(<Wizard prompt="help farmers" />);
    await userEvent.click(button("Rephrase with AI"));

    expect(promptField()).toHaveValue("help farmers");
    expect(onNotify).toHaveBeenCalledWith("Couldn't rephrase the prompt", "Try again shortly.");
    expect(button("Rephrase with AI")).toBeEnabled();
  });

  it("never replaces a prompt that changed while it was being rewritten", async () => {
    const finish = pendingRewrite();
    render(<Wizard prompt="help farmers" />);
    await userEvent.click(button("Rephrase with AI"));
    expect(button("Rephrasing…")).toBeDisabled();

    edit("a newer prompt");
    await finish("# Role");
    expect(promptField()).toHaveValue("a newer prompt");
    expect(onNotify).toHaveBeenCalledWith("Prompt not rephrased", expect.any(String));
  });

  it("leaves the prompt alone and says so when the step closes first", async () => {
    const finish = pendingRewrite();
    const onChange = vi.fn();
    const { unmount } = render(
      <PromptKnowledgeStep
        form={{ ...DEFAULT_FORM, prompt: "help farmers" }}
        onChange={onChange}
        onOpenLibrary={vi.fn()}
        onNotify={onNotify}
      />,
    );
    await userEvent.click(button("Rephrase with AI"));
    unmount();
    await finish("# Role");
    expect(onChange).not.toHaveBeenCalled();
    expect(onNotify).toHaveBeenCalledWith("Prompt not rephrased", expect.any(String));
  });

  it("needs a prompt, and one that isn't too long", async () => {
    const { unmount } = render(<Wizard prompt="  " />);
    expect(button("Rephrase with AI")).toBeDisabled();
    unmount();

    render(<Wizard prompt={"a".repeat(4001)} />);
    await userEvent.click(button("Rephrase with AI"));
    expect(rephraseApi).not.toHaveBeenCalled();
    expect(onNotify).toHaveBeenCalledWith("Prompt too long", expect.stringContaining("4,000"));
  });
});
