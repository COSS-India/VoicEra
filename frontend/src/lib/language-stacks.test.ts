import { describe, expect, it } from "vitest";
import { EMPTY_LANGUAGE_STACK, patchLanguageStack } from "@/lib/language-stacks";

describe("TTS settings in the agent wizard", () => {
  const en = {
    ...EMPTY_LANGUAGE_STACK,
    ttsProvider: "gnani",
    ttsModel: "timbre-v2.5",
    ttsExtra: { speed: 1.1 },
  };

  it.each([{ ttsModel: "timbre-v3.0" }, { ttsProvider: "other" }])(
    "drops the old model's speed when the selection changes",
    (selection) => {
      expect(patchLanguageStack({ en }, "en", selection).en.ttsExtra).toEqual({});
    },
  );

  it("keeps the selected speed when another service changes", () => {
    expect(patchLanguageStack({ en }, "en", { sttModel: "prisma-v3.0" }).en.ttsExtra)
      .toEqual({ speed: 1.1 });
  });
});
