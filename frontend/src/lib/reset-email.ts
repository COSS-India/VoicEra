/** Hands the email typed on sign-in (or invite join) to the forgot-password
 * page through sessionStorage, so it never appears in a URL. */
export const RESET_EMAIL_KEY = "voicera_reset_email";

/** The handed-over email. Side-effect free, so it is safe in a state initializer. */
export function readResetEmail(): string {
  if (typeof window === "undefined") return "";
  try {
    return sessionStorage.getItem(RESET_EMAIL_KEY) ?? "";
  } catch {
    return "";
  }
}

export function clearResetEmail(): void {
  try {
    sessionStorage.removeItem(RESET_EMAIL_KEY);
  } catch {
    /* private mode */
  }
}
