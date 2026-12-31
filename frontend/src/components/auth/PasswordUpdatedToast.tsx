"use client";

import { useCallback, useEffect, useState } from "react";
import { NoticeToast } from "@/components/ui/NoticeToast";
import { takeNotice } from "@/lib/auth-notice";

/** Confirms a new password once the workspace has opened. */
export function PasswordUpdatedToast() {
  const [open, setOpen] = useState(false);
  const close = useCallback(() => setOpen(false), []);

  useEffect(() => {
    if (takeNotice("password_updated")) setOpen(true);
  }, []);

  return open ? (
    <NoticeToast tone="success" message="Password updated. Use it next time you sign in." onClose={close} />
  ) : null;
}
