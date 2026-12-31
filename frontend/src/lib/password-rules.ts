/** Rules for a user's own password. Keep in step with check_rules() in
 * apps/api/app/services/password_service.py, which has the final say. */
export const PASSWORD_RULES = [
  { label: "8+ characters", test: (p: string) => p.length >= 8 },
  { label: "One uppercase", test: (p: string) => /[A-Z]/.test(p) },
  { label: "One number", test: (p: string) => /[0-9]/.test(p) },
  { label: "One symbol", test: (p: string) => /[^A-Za-z0-9\s]/.test(p) },
] as const;

export const RULES_MESSAGE =
  "Use at least 8 characters, with one uppercase letter, one number and one symbol.";
export const TOO_LONG_MESSAGE = "That password is too long. Use 72 characters or fewer.";
export const MISMATCH_MESSAGE = "The passwords don't match.";

/** What is wrong with a new password, or null when it can be saved. */
export function passwordProblem(password: string): string | null {
  if (new TextEncoder().encode(password).length > 72) return TOO_LONG_MESSAGE;
  return PASSWORD_RULES.every((rule) => rule.test(password)) ? null : RULES_MESSAGE;
}
