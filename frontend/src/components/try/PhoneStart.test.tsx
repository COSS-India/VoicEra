import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { PhoneStart } from "@/components/try/PhoneCall";

const ERROR = "Enter a valid 10-digit mobile number, like +91 98765 43210.";

function renderStart() {
  const onCall = vi.fn();
  render(<PhoneStart callerId="+91 ******0201" workspace={false} starting={false} blocked={false} onCall={onCall} />);
  return { onCall, field: screen.getByLabelText("Your mobile number"), call: screen.getByRole("button", { name: /Call my phone/ }) };
}

describe("PhoneStart", () => {
  it("explains a wrong number on Call instead of doing nothing, and doesn't call", async () => {
    const user = userEvent.setup();
    const { onCall, field, call } = renderStart();
    await user.clear(field);
    await user.type(field, "987654321");
    expect(call).toBeEnabled();

    await user.click(call);
    expect(screen.getByText(ERROR)).toBeInTheDocument();
    expect(field).toHaveAttribute("aria-invalid", "true");
    expect(field).toHaveFocus();
    expect(onCall).not.toHaveBeenCalled();
  });

  it("shows the error once the field is left, not while typing", async () => {
    const user = userEvent.setup();
    renderStart();
    const field = screen.getByLabelText("Your mobile number");
    await user.type(field, "98765");
    expect(screen.queryByText(ERROR)).not.toBeInTheDocument();
    await user.tab();
    expect(screen.getByText(ERROR)).toBeInTheDocument();
  });

  it("doesn't flag the prefilled country code alone", async () => {
    const user = userEvent.setup();
    renderStart();
    await user.click(screen.getByLabelText("Your mobile number"));
    await user.tab();
    expect(screen.queryByText(ERROR)).not.toBeInTheDocument();
  });

  it("calls a valid number", async () => {
    const user = userEvent.setup();
    const { onCall, field, call } = renderStart();
    await user.type(field, "98765 43210");
    await user.click(call);
    expect(onCall).toHaveBeenCalledWith("+91 98765 43210");
    expect(screen.queryByText(ERROR)).not.toBeInTheDocument();
  });
});
