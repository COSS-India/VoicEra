import { describe, expect, it } from "vitest";
import { parseTranscript, translationTargetLang } from "@/lib/transcript";

describe("parseTranscript", () => {
  it("skips empty turns so they don't render as blank bubbles", () => {
    const raw = "[2026-12-11T09:34:32Z] user: 1, 2, 3.\n[2026-12-11T09:34:34Z] user: \n[2026-12-11T09:34:44Z] user: Go ahead.";
    expect(parseTranscript(raw).map((l) => l.content)).toEqual(["1, 2, 3.", "Go ahead."]);
  });
});

describe("translationTargetLang", () => {
  it("keeps a supported browser language as its base code", () => {
    expect(translationTargetLang("hi-IN")).toBe("hi");
    expect(translationTargetLang("en-US")).toBe("en");
    expect(translationTargetLang("or")).toBe("or");
  });

  it("falls back to English for languages the backend doesn't serve", () => {
    expect(translationTargetLang("fr-FR")).toBe("en");
    expect(translationTargetLang("qq")).toBe("en");
    expect(translationTargetLang("")).toBe("en");
  });
});
