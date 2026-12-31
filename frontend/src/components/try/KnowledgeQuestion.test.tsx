import { useState } from "react";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { KnowledgeQuestion, newSetup } from "@/components/try/SetupQuestions";
import type { DemoSector, DemoSources, DemoTemplate } from "@/lib/api/try-agent";

const card = (type: string, n: number) => ({ card_id: `${type}-${n}`, title: `${type} document ${n}`, type, status: "Verified" });
const CARDS = [
  ...[1, 2, 3, 4, 5, 6, 7].map((n) => card("Service", n)),
  card("Rule", 1),
  card("Benefit", 1),
  card("Benefit", 2),
];
const ids = (cards: typeof CARDS) => cards.map((c) => c.card_id);
/** Best first, as the API ranks them: the rule leads, the benefits are left out. */
const SUGGESTED = ["Rule-1", ...ids(CARDS.slice(0, 7))];

function Harness({ suggested = SUGGESTED }: { suggested?: string[] }) {
  const [setup, setSetup] = useState(newSetup("T-RESOLVE"));
  return (
    <>
      <KnowledgeQuestion
        template={{ template_id: "T-RESOLVE", name: "Complaints and grievances", job: "RESOLVE", q2: "What should it know?" } as DemoTemplate}
        sector={{ sector_id: "S-HEALTH", name: "Health" } as DemoSector}
        sources={{ cards: { count: CARDS.length, preview: CARDS.slice(0, 4), items: CARDS, suggested }, flows: [] } as unknown as DemoSources}
        setup={setup}
        onSetup={(patch) => setSetup((s) => ({ ...s, ...patch }))}
        onBack={() => {}}
        onNext={() => {}}
      />
      <output>{setup.excludedCards.join(",")}</output>
    </>
  );
}

const button = (name: string | RegExp) => screen.getByRole("button", { name });
const tab = (name: string) => screen.getByRole("tab", { name });
const documents = () => screen.queryAllByRole("button", { name: /document \d/ }).map((b) => b.title.split(" ·")[0]);
const openDocuments = () => userEvent.click(button("Choose documents"));

describe("KnowledgeQuestion", () => {
  it("puts uploading a document first, before the built-in documents", () => {
    render(<Harness />);
    const own = screen.getByRole("region", { name: "Add your own knowledge" });
    const builtIn = screen.getByRole("region", { name: "Built-in knowledge base" });
    expect(own.compareDocumentPosition(builtIn)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(own.querySelector("button")).toHaveTextContent("Upload a document");
  });

  it("opens on the suggested documents, best first, and says the agent uses the others too", async () => {
    render(<Harness />);
    await openDocuments();
    expect(tab("Suggested 8")).toHaveAttribute("aria-selected", "true");
    expect(documents()).toHaveLength(6);
    expect(documents()[0]).toBe("Rule document 1");
    await userEvent.click(button("Show all 8 suggested documents"));
    expect(documents()).toHaveLength(8);
    expect(documents()).not.toContain("Benefit document 1");
    expect(screen.getByText(/The agent also uses 2 other documents, listed under All/)).toBeInTheDocument();
    expect(screen.getByText(/10 of 10 documents for Health/)).toBeInTheDocument();

    await userEvent.click(tab("All 10"));
    expect(documents()).toContain("Benefit document 1");
  });

  it("searches every document, and only the suggested ones when that tab is picked again", async () => {
    render(<Harness />);
    await openDocuments();
    await userEvent.type(screen.getByRole("searchbox"), "document 1");
    expect(tab("All 10")).toHaveAttribute("aria-selected", "true");
    expect(documents()).toEqual(["Service document 1", "Rule document 1", "Benefit document 1"]);
    await userEvent.click(tab("Suggested 8"));
    expect(documents()).toEqual(["Rule document 1", "Service document 1"]);
  });

  it("deselects only the suggested documents from their tab", async () => {
    render(<Harness />);
    await openDocuments();
    await userEvent.click(button("Deselect all suggested"));
    const excluded = screen.getByRole("status").textContent!.split(",");
    expect(excluded.sort()).toEqual([...SUGGESTED].sort());
  });

  it("asks for a document or link when the built-in documents are turned off", async () => {
    render(<Harness />);
    await userEvent.click(screen.getByRole("switch", { name: "Use the built-in knowledge base" }));
    expect(screen.getByText(/Off · the agent answers only from what you add above/)).toBeInTheDocument();
    expect(screen.getByText(/^Add a document or link, or turn on the built-in knowledge base/)).toBeInTheDocument();
  });

  it.each([
    ["none are suggested", []],
    ["all are suggested", ids(CARDS)],
  ])("shows every document when %s", async (_, suggested) => {
    render(<Harness suggested={suggested} />);
    await openDocuments();
    expect(screen.queryByRole("tab", { name: /Suggested/ })).not.toBeInTheDocument();
    expect(tab("All 10")).toHaveAttribute("aria-selected", "true");
  });
});
