import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MotionGlobalConfig } from "framer-motion";
import { beforeEach, expect, test, vi } from "vitest";
import SetPasswordPage from "./page";
import { takeNotice } from "@/lib/auth-notice";
import { getSession, saveSession } from "@/lib/auth-storage";
import { passwordProblem, RULES_MESSAGE, TOO_LONG_MESSAGE } from "@/lib/password-rules";

const router = vi.hoisted(() => ({ replace: vi.fn(), push: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => router }));
vi.mock("@/components/auth/AuthHero", () => ({ AuthHero: () => null }));

const SESSION = { accessToken: "temp", email: "a.rao@adopter.org", orgId: "o1", role: "super_admin" };

function reply(status: number, body: unknown) {
  const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify(body), { status }));
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function fill(password: string, confirm = password) {
  fireEvent.change(screen.getByLabelText("New password"), { target: { value: password } });
  fireEvent.blur(screen.getByLabelText("New password"));
  fireEvent.change(screen.getByLabelText("Confirm new password"), { target: { value: confirm } });
  fireEvent.blur(screen.getByLabelText("Confirm new password"));
}

const save = () => screen.getByRole("button", { name: "Save and continue" });

MotionGlobalConfig.skipAnimations = true;

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  router.replace.mockClear();
  window.history.replaceState(null, "", "/set-password");
  saveSession({ ...SESSION, mustChangePassword: true });
});

test("password rules", () => {
  for (const weak of ["Short#1", "nouppercase#1", "NoNumber#here", "NoSymbol123", "Space only 1"]) {
    expect(passwordProblem(weak)).toBe(RULES_MESSAGE);
  }
  expect(passwordProblem("Aa1#" + "x".repeat(69))).toBe(TOO_LONG_MESSAGE);
  expect(passwordProblem("Monsoon#2027")).toBeNull();
});

test("the button unlocks only when the rules are met and both match", () => {
  render(<SetPasswordPage />);
  expect(save()).toBeDisabled();
  fill("weak");
  expect(screen.getByText(RULES_MESSAGE)).toBeInTheDocument();
  expect(save()).toBeDisabled();
  fill("Monsoon#2027", "Monsoon#2028");
  expect(screen.getByText("The passwords don't match.")).toBeInTheDocument();
  expect(save()).toBeDisabled();
  fill("Monsoon#2027");
  expect(save()).toBeEnabled();
});

test("saving opens the workspace with the new session", async () => {
  const fetchMock = reply(200, {
    status: "success", access_token: "new", org_id: "o1", role: "super_admin", is_first_login: true,
  });
  render(<SetPasswordPage />);
  fill("Monsoon#2027");
  fireEvent.click(save());
  await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/dashboard"));
  expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ new_password: "Monsoon#2027" });
  expect(getSession()).toMatchObject({ accessToken: "new", email: SESSION.email });
  expect(getSession()?.mustChangePassword).toBeFalsy();
  expect(takeNotice("password_updated")).toBe("password_updated");
  expect(localStorage.getItem("voicera_walkthrough_pending")).toBe("1");
});

test("the temporary password is refused under the field", async () => {
  const message = "Choose a password different from the temporary one.";
  reply(400, { detail: { code: "same_password", message } });
  render(<SetPasswordPage />);
  fill("Monsoon#2027");
  fireEvent.click(save());
  expect(await screen.findByText(message)).toBeInTheDocument();
});

test("a failed save says so and can be tried again", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
  render(<SetPasswordPage />);
  fill("Monsoon#2027");
  fireEvent.click(save());
  expect(await screen.findByText(/Couldn't save your password/)).toBeInTheDocument();
  expect(save()).toBeEnabled();
});

test("an ended session is explained on the sign-in page", async () => {
  reply(401, { detail: { code: "session_ended", message: "x" } });
  render(<SetPasswordPage />);
  fill("Monsoon#2027");
  fireEvent.click(save());
  await waitFor(() => expect(getSession()).toBeNull());
  expect(takeNotice("setup_ended")).toBe("setup_ended");
});

test("only for sessions that need it", () => {
  saveSession(SESSION);
  const { unmount } = render(<SetPasswordPage />);
  expect(router.replace).toHaveBeenCalledWith("/dashboard");
  unmount();
  localStorage.clear();
  render(<SetPasswordPage />);
  expect(router.replace).toHaveBeenLastCalledWith("/");
});
