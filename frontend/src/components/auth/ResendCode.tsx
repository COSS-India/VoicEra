"use client";

import { useEffect, useState } from "react";

function clock(seconds: number): string {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

/**
 * "Didn't get it? Resend code in 0:24", then a link once `availableAt` passes.
 * Screen readers hear only when resending becomes available, not every tick.
 */
export function ResendCode({
  availableAt,
  onResend,
  busy = false,
  prompt = "Didn't get it?",
  action = "Resend code",
}: {
  /** Epoch milliseconds when another email may be requested. */
  availableAt: number;
  onResend: () => void;
  busy?: boolean;
  prompt?: string;
  action?: string;
}) {
  const [now, setNow] = useState(() => Date.now());
  const left = Math.max(0, Math.ceil((availableAt - now) / 1000));

  useEffect(() => {
    const timer = window.setInterval(() => {
      const tick = Date.now();
      setNow(tick);
      if (tick >= availableAt) window.clearInterval(timer);
    }, 1000);
    return () => window.clearInterval(timer);
  }, [availableAt]);

  return (
    <p className="m-0 text-center text-[12.5px] text-v-muted">
      {prompt}{" "}
      {left > 0 ? (
        <span>
          {action} in {clock(left)}
        </span>
      ) : (
        <button
          type="button"
          onClick={onResend}
          disabled={busy}
          className="cursor-pointer font-medium text-v-accent hover:text-v-accent-deep disabled:cursor-not-allowed disabled:opacity-50"
        >
          {action.charAt(0).toLowerCase() + action.slice(1)}
        </button>
      )}
      <span className="sr-only" aria-live="polite">
        {left === 0 ? "You can ask for another email now." : ""}
      </span>
    </p>
  );
}
