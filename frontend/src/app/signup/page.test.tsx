import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import SignUpPage from "@/app/signup/page";

const navigation = vi.hoisted(() => ({ params: new URLSearchParams() }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  useSearchParams: () => navigation.params,
}));
vi.mock("@/components/auth/AuthHero", () => ({ AuthHero: () => null }));
vi.mock("@/components/auth/DemoAgentNote", () => ({ DemoAgentNote: () => null }));
vi.mock("@/lib/api/users", () => ({
  getAuthOptions: vi.fn().mockResolvedValue({ email_enabled: false, email_verification_required: false }),
  requestSignUpCode: vi.fn(),
  verifySignUpCode: vi.fn(),
}));
vi.mock("@/lib/api/members", () => ({
  joinOrganisation: vi.fn(),
  lookupInvitation: vi.fn().mockResolvedValue({
    email: "new@example.org",
    org_name: "COSS India",
    role_label: "Member",
    account_exists: false,
    expires_at: null,
  }),
}));
vi.mock("@/lib/api-client", () => ({ signup: vi.fn() }));

function rule(label: string) {
  return screen.getByText(label).closest("li") as HTMLElement;
}

describe("sign-up details", () => {
  beforeEach(() => {
    navigation.params = new URLSearchParams();
  });

  it("explains every problem on Continue instead of doing nothing", async () => {
    const user = userEvent.setup();
    render(<SignUpPage />);

    const submit = await screen.findByRole("button", { name: "Continue" });
    expect(submit).toBeEnabled();
    // The browser's own checks would show before ours.
    expect(submit.closest("form")).toHaveAttribute("novalidate");
    await user.click(submit);

    expect(screen.getByText("Enter your full name")).toBeInTheDocument();
    expect(screen.getByText("Enter a valid email address")).toBeInTheDocument();
    expect(screen.getByText("Type your password again")).toBeInTheDocument();
    expect(rule("8+ characters")).toHaveClass("text-v-danger");
    expect(screen.getByLabelText("Full name")).toHaveFocus();
    expect(screen.getByLabelText("Full name")).toHaveAttribute("aria-invalid", "true");
    expect(screen.queryByText("Your organisation")).not.toBeInTheDocument();
  });

  it("turns unmet password rules red when the password field is left", async () => {
    const user = userEvent.setup();
    render(<SignUpPage />);

    const password = await screen.findByLabelText("Password");
    await user.type(password, "abcdefgh1");
    expect(rule("One uppercase")).toHaveClass("text-v-muted");

    await user.tab();
    expect(rule("One uppercase")).toHaveClass("text-v-danger");
    expect(rule("One symbol")).toHaveClass("text-v-danger");
    expect(rule("One number")).toHaveClass("text-v-accent");
    expect(password).toHaveAttribute("aria-invalid", "true");
    // Other fields aren't flagged before Continue is pressed.
    expect(screen.queryByText("Enter your full name")).not.toBeInTheDocument();
  });

  it("moves focus to the password when only the password is wrong", async () => {
    const user = userEvent.setup();
    render(<SignUpPage />);

    await user.type(await screen.findByLabelText("Full name"), "Jane Doe");
    await user.type(screen.getByLabelText("Email"), "jane@example.org");
    await user.type(screen.getByLabelText("Password"), "short");
    await user.type(screen.getByLabelText("Confirm password"), "short");
    await user.click(screen.getByRole("button", { name: "Continue" }));

    expect(screen.getByLabelText("Password")).toHaveFocus();
    expect(rule("8+ characters")).toHaveClass("text-v-danger");
    expect(screen.queryByText("Enter your full name")).not.toBeInTheDocument();
  });

  it("continues to the organisation step once everything is valid", async () => {
    const user = userEvent.setup();
    render(<SignUpPage />);

    await user.type(await screen.findByLabelText("Full name"), "Jane Doe");
    await user.type(screen.getByLabelText("Email"), "jane@example.org");
    await user.type(screen.getByLabelText("Password"), "Str0ng#pass");
    await user.type(screen.getByLabelText("Confirm password"), "Str0ng#pass");
    await user.click(screen.getByRole("button", { name: "Continue" }));

    expect(await screen.findByText("Your organisation")).toBeInTheDocument();
  });
});

describe("invitation sign-up", () => {
  it("shows the unmet rules in red when Join is pressed", async () => {
    navigation.params = new URLSearchParams("invite=tok-1");
    const user = userEvent.setup();
    render(<SignUpPage />);

    const join = await screen.findByRole("button", { name: "Join COSS India" });
    expect(join).toBeEnabled();
    await user.type(screen.getByLabelText("Full name"), "Jane Doe");
    await user.type(screen.getByLabelText("Password"), "abc");
    await user.click(join);

    await waitFor(() => expect(screen.getByLabelText("Password")).toHaveFocus());
    expect(rule("One uppercase")).toHaveClass("text-v-danger");
    expect(screen.getByText("Type your password again")).toBeInTheDocument();
  });
});
