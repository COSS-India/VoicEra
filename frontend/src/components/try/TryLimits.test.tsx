import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { PhoneNotAnswered, endReason } from "@/components/try/TryLimits";

describe("endReason", () => {
  it("tells a busy line and a failed call apart from no answer", () => {
    expect(endReason("busy")).toBe("busy");
    expect(endReason("failed")).toBe("failed");
    expect(endReason("cancelled")).toBe("failed");
    expect(endReason("no_answer")).toBe("no_answer");
    expect(endReason("completed")).toBe("no_answer");
  });
});

describe("PhoneNotAnswered", () => {
  it("says the call didn't go through when it failed", () => {
    const noop = () => {};
    render(
      <PhoneNotAnswered to="+91 ******4321" status="failed" retriesLeft={2} calling={false} error="" onCallAgain={noop} onEditNumber={noop} onNewAgent={noop} />,
    );
    expect(screen.getByText(/didn't go through/)).toBeInTheDocument();
    expect(screen.queryByText(/No answer/)).not.toBeInTheDocument();
  });
});
