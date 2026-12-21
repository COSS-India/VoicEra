import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import ResetPasswordPage from "@/app/reset-password/page";
import { resetPassword } from "@/lib/api/users";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  useSearchParams: () => new URLSearchParams("token=tok-1"),
}));
vi.mock("@/components/auth/AuthHero", () => ({ AuthHero: () => null }));
vi.mock("@/lib/api/users", () => ({
  checkResetLink: vi.fn().mockResolvedValue({ email: "jane@example.org" }),
  resetPassword: vi.fn(),
}));

describe("reset password", () => {
  it("shows the unmet rules in red on Save instead of doing nothing", async () => {
    const user = userEvent.setup();
    render(<ResetPasswordPage />);

    const save = await screen.findByRole("button", { name: "Save and sign in" });
    expect(save).toBeEnabled();
    await user.type(screen.getByLabelText("New password"), "abcdefgh");
    await user.click(save);

    const upper = screen.getByText("One uppercase").closest("li");
    expect(upper).toHaveClass("text-v-danger");
    expect(screen.getByLabelText("New password")).toHaveFocus();
    expect(screen.getByText("Type your new password again.")).toBeInTheDocument();
    expect(resetPassword).not.toHaveBeenCalled();
  });
});
