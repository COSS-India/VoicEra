import { describe, expect, it } from "vitest";
import { asciiDigits } from "./CodeInput";

describe("asciiDigits", () => {
  it("writes digits from Indic, Arabic-Indic and fullwidth keyboards as 0-9", () => {
    expect(asciiDigits("४८२९१३")).toBe("482913"); // Devanagari
    expect(asciiDigits("৪৮২")).toBe("482"); // Bengali
    expect(asciiDigits("٤٨٢")).toBe("482"); // Arabic-Indic
    expect(asciiDigits("１２３")).toBe("123"); // fullwidth
  });

  it("leaves ASCII digits and other characters for the caller to filter", () => {
    expect(asciiDigits("482 913")).toBe("482 913");
    expect(asciiDigits("a-1")).toBe("a-1");
  });
});
