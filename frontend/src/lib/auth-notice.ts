/** One-time messages carried across a page change around sign-in. */
export type AuthNotice = "password_reset" | "setup_ended" | "password_updated";

const KEY = "voicera_auth_notice";

export function leaveNotice(notice: AuthNotice) {
  try {
    sessionStorage.setItem(KEY, notice);
  } catch {
    /* private mode / blocked storage */
  }
}

/** Returns the notice once, if it is one of `wanted`. */
export function takeNotice(...wanted: AuthNotice[]): AuthNotice | null {
  try {
    const found = sessionStorage.getItem(KEY) as AuthNotice | null;
    if (!found || !wanted.includes(found)) return null;
    sessionStorage.removeItem(KEY);
    return found;
  } catch {
    return null;
  }
}
