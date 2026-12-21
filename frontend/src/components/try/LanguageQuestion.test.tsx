import { useState } from "react";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { LanguageQuestion, newSetup, toAnswers } from "@/components/try/SetupQuestions";
import type { DemoTemplate, TryCatalogue, TryLanguage } from "@/lib/api/try-agent";

const TEMPLATE = { template_id: "T-ANSWER", name: "Citizen helpline" } as DemoTemplate;
const LANGUAGES: TryLanguage[] = [
  { code: "kn", name: "Kannada", native: "ಕನ್ನಡ" },
  { code: "hi", name: "Hindi", native: "हिन्दी" },
  { code: "en", name: "English", native: "English" },
  { code: "ta", name: "Tamil", native: "தமிழ்" },
  { code: "as", name: "Assamese", native: "অসমীয়া", call_ready: false },
];
const CATALOGUE = { languages: LANGUAGES } as TryCatalogue;

function Harness({ initial = [] as string[] }) {
  const [codes, setCodes] = useState(initial);
  return (
    <>
      <LanguageQuestion template={TEMPLATE} catalogue={CATALOGUE} selected={codes} onChange={setCodes} onBack={() => {}} onNext={() => {}} />
      <output data-testid="picked">{codes.join(",")}</output>
    </>
  );
}

const button = (name: string) => screen.getByRole("button", { name: new RegExp(name) });
const picked = () => screen.getByTestId("picked").textContent;

describe("LanguageQuestion", () => {
  it("picks up to three languages, the first opening the call", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    expect(screen.getByRole("button", { name: /Next/ })).toBeDisabled();

    await user.click(button("Kannada"));
    expect(button("Kannada")).not.toHaveTextContent("opens the call");
    await user.click(button("Hindi"));
    await user.click(button("English"));
    expect(picked()).toBe("kn,hi,en");
    expect(button("Kannada")).toHaveTextContent("opens the call");
    expect(button("Tamil")).toBeDisabled();
    expect(screen.getByRole("button", { name: /Next/ })).toBeEnabled();

    // Removing the opening language makes the next one open the call.
    await user.click(button("Kannada"));
    expect(picked()).toBe("hi,en");
    expect(button("Hindi")).toHaveTextContent("opens the call");
    expect(button("Tamil")).toBeEnabled();
  });

  it("drops a pinned language that can't take test calls on the next pick", async () => {
    const user = userEvent.setup();
    render(<Harness initial={["as"]} />);
    expect(screen.getByRole("button", { name: /Next/ })).toBeDisabled();
    await user.click(button("Hindi"));
    expect(picked()).toBe("hi");
    expect(screen.getByRole("button", { name: /Next/ })).toBeEnabled();
  });
});

describe("toAnswers", () => {
  it("sends the extra languages only when there are some", () => {
    const setup = { ...newSetup("T-ANSWER"), sectorId: "S-AGRI", language: "kn" };
    expect(toAnswers(setup)).not.toHaveProperty("extra_languages");
    expect(toAnswers({ ...setup, extraLanguages: ["hi", "en"] })).toMatchObject({ language: "kn", extra_languages: ["hi", "en"] });
  });
});
