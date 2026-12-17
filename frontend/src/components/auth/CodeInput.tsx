"use client";

import { useId, useState } from "react";

export const CODE_LENGTH = 6;

// The zero of each digit set a phone keyboard here may type instead of 0-9:
// Arabic-Indic, Extended Arabic-Indic, the Indic scripts, and fullwidth.
const DIGIT_ZEROS = [0x660, 0x6f0, 0x966, 0x9e6, 0xa66, 0xae6, 0xb66, 0xbe6, 0xc66, 0xce6, 0xd66, 0xff10];

/** `raw` with every digit written as 0-9 ("४८२" becomes "482"); other characters stay. */
export function asciiDigits(raw: string): string {
  return Array.from(raw, (ch) => {
    const point = ch.codePointAt(0) ?? 0;
    const zero = DIGIT_ZEROS.find((z) => point >= z && point <= z + 9);
    return zero === undefined ? ch : String(point - zero);
  }).join("");
}

/**
 * A 6-digit code entry drawn as six boxes. It is one real input underneath, so
 * paste, the phone's "from Messages/Mail" autofill and screen readers all work.
 * Digits in other scripts become 0-9 and anything else is dropped (a pasted
 * "482 913" becomes 482913); there is no maxLength, which would cut a pasted
 * code before the space is removed.
 */
export function CodeInput({
  label,
  value,
  onChange,
  onComplete,
  invalid = false,
  describedBy,
  disabled = false,
  autoFocus = false,
}: {
  label: string;
  value: string;
  onChange: (digits: string) => void;
  /** Called once when the sixth digit arrives. */
  onComplete?: (digits: string) => void;
  invalid?: boolean;
  describedBy?: string;
  disabled?: boolean;
  autoFocus?: boolean;
}) {
  const id = useId();
  const [focused, setFocused] = useState(false);
  const active = Math.min(value.length, CODE_LENGTH - 1);

  function handle(raw: string) {
    const digits = asciiDigits(raw).replace(/\D/g, "").slice(0, CODE_LENGTH);
    onChange(digits);
    if (digits.length === CODE_LENGTH && digits !== value) onComplete?.(digits);
  }

  return (
    <div className="flex flex-col gap-2.5">
      <label htmlFor={id} className="text-[13px] font-medium">
        {label}
      </label>
      <div className="relative">
        <div className="grid grid-cols-6 gap-2" aria-hidden>
          {Array.from({ length: CODE_LENGTH }, (_, i) => (
            <div
              key={i}
              className={`flex h-12 items-center justify-center rounded-v-sm border bg-white font-mono text-xl font-semibold text-v-fg sm:h-14 ${
                invalid
                  ? "border-v-danger text-v-danger"
                  : focused && i === active
                    ? "border-v-accent ring-2 ring-v-accent/25"
                    : "border-v-line-strong"
              }`}
            >
              {value[i] ?? ""}
            </div>
          ))}
        </div>
        <input
          id={id}
          type="text"
          inputMode="numeric"
          autoComplete="one-time-code"
          value={value}
          onChange={(e) => handle(e.target.value)}
          onFocus={() => setFocused(true)}
          onBlur={() => setFocused(false)}
          aria-invalid={invalid || undefined}
          aria-describedby={describedBy}
          disabled={disabled}
          autoFocus={autoFocus}
          className="absolute inset-0 h-full w-full cursor-text bg-transparent text-transparent caret-transparent outline-none selection:bg-transparent disabled:cursor-not-allowed"
        />
      </div>
    </div>
  );
}
