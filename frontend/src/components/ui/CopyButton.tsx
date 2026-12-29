"use client";

import { useState } from "react";
import { Check, Copy } from "lucide-react";

const VARIANT_CLASSES = {
  /** Bordered button, always visible. */
  outline:
    "size-7 rounded-v-sm border border-v-line text-v-muted hover:border-v-accent hover:text-v-accent",
  /**
   * Borderless icon for dense detail lists. Hidden until its `group/copy`
   * ancestor is hovered, or it has keyboard focus; always shown on touch
   * screens. Its space stays reserved so the text never shifts.
   */
  subtle:
    "size-5 rounded text-v-muted opacity-0 hover:text-v-accent focus-visible:opacity-100 group-hover/copy:opacity-100 [@media(hover:none)]:opacity-100",
} as const;

/** Icon button that copies `value` and briefly shows a check mark. */
export function CopyButton({
  value,
  label = "Copy",
  variant = "outline",
}: {
  value: string;
  label?: string;
  variant?: keyof typeof VARIANT_CLASSES;
}) {
  const [copied, setCopied] = useState(false);

  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      /* clipboard unavailable */
    }
  }

  return (
    <button
      type="button"
      aria-label={label}
      title={copied ? "Copied" : label}
      onClick={copy}
      className={`flex shrink-0 cursor-pointer items-center justify-center transition-colors ${VARIANT_CLASSES[variant]} ${
        copied ? "!opacity-100" : ""
      }`}
    >
      {copied ? <Check className="size-3.5" strokeWidth={1.75} /> : <Copy className="size-3.5" strokeWidth={1.75} />}
    </button>
  );
}
