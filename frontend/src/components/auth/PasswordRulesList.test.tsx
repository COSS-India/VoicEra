import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { PasswordRulesList } from "@/components/auth/PasswordRulesList";

function rule(label: string) {
  return screen.getByText(label).closest("li") as HTMLElement;
}

describe("PasswordRulesList", () => {
  it("shows unmet rules as neutral hints until errors are asked for", () => {
    render(<PasswordRulesList password="abc" />);
    expect(rule("One uppercase")).toHaveClass("text-v-muted");
    expect(rule("One uppercase")).toHaveTextContent("(not met yet)");
  });

  it("turns only the unmet rules red when errors are shown", () => {
    render(<PasswordRulesList password="abcdefgh1" showErrors />);
    expect(rule("8+ characters")).toHaveClass("text-v-accent");
    expect(rule("One number")).toHaveClass("text-v-accent");
    expect(rule("One uppercase")).toHaveClass("text-v-danger");
    expect(rule("One uppercase")).toHaveTextContent("(not met)");
    expect(rule("One symbol")).toHaveClass("text-v-danger");
  });
});
