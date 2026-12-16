/** Hands the email typed on sign-in (or invite join) to the forgot-password
 * page through sessionStorage, so it never appears in a URL. */
const RESET_EMAIL_KEY = "voicera_reset_email";

export function saveResetEmail(email: string): void {
  try {
    sessionStorage.setItem(RESET_EMAIL_KEY, email.trim());
  } catch {
    /* private mode: the reset page starts empty */
  }
}

/** The handed-over email ("" on the server). Read it through useSyncExternalStore
 * with a "" server snapshot, so hydration matches the pre-rendered page. */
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
