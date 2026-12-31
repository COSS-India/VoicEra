import { describe, expect, it } from "vitest";
import { previewText } from "@/lib/voice-preview-text";

describe("previewText", () => {
  it("speaks a short greeting whole, without its placeholders", () => {
    expect(previewText("Hello {{name}}, how can I help?", 300)).toBe("Hello, how can I help?");
  });

  it.each([
    ["Hello there. This part is far too long.", "Hello there."],
    ["नमस्ते जी। यह हिस्सा बहुत लंबा है।", "नमस्ते जी।"],
    ["No sentence ends in this one", "No sentence ends"],
    ["Unbrokenwordlongerthanthelimit", "Unbrokenwordlongert"],
  ])("cuts a long greeting at a sentence, else a word: %s", (greeting, spoken) => {
    expect(previewText(greeting, 19)).toBe(spoken);
  });

  it("is empty when there is nothing to speak", () => {
    expect(previewText(" {{name}} ", 300)).toBe("");
  });
});
