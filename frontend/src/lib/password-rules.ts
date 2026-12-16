/** The password rules for new passwords. The API enforces the same ones
 * (apps/api/app/auth.py, password_problem), counting characters (code points) as Python does. */
export const PASSWORD_MAX_LENGTH = 128;

export const PASSWORD_RULES = [
  { id: "length", label: "8+ characters", test: (pw: string) => [...pw].length >= 8 && [...pw].length <= PASSWORD_MAX_LENGTH },
  { id: "upper", label: "One uppercase", test: (pw: string) => /[A-Z]/.test(pw) },
  { id: "number", label: "One number", test: (pw: string) => /[0-9]/.test(pw) },
  { id: "symbol", label: "One symbol", test: (pw: string) => /[^A-Za-z0-9]/.test(pw) },
] as const;

export function passwordRulesMet(pw: string): boolean {
  return PASSWORD_RULES.every((rule) => rule.test(pw));
}
