"use client";

import { useEffect, useRef, useState } from "react";
import { useClampToViewport } from "@/components/ui/useClampToViewport";

export function Tooltip({
  text,
  children,
  className = "",
  side = "bottom",
  openOnTap = false,
  delayed = false,
}: {
  text: string;
  children: React.ReactNode;
  /** Merged onto the wrapping span — e.g. "w-full" so the tooltip doesn't
   * shrink a block-level child (a grid item, a full-width button) to its
   * content width. */
  className?: string;
  /** Which side of the trigger the tooltip opens on — "top" for triggers
   * pinned near the bottom of the viewport (e.g. a floating launcher)
   * where opening below would run off-screen. Defaults to "bottom". */
  side?: "top" | "bottom";
  /** A tap or click on the trigger toggles the tooltip, for touch screens
   * where there is no hover. A tap elsewhere or Escape closes it. */
  openOnTap?: boolean;
  /** Fades in after a short rest on the trigger and closes on a click, for a
   * button that is clear without it. */
  delayed?: boolean;
}) {
  const [hover, setHover] = useState(false);
  const [focused, setFocused] = useState(false);
  const [pinned, setPinned] = useState(false);
  const open = hover || focused || pinned;
  const wrapperRef = useRef<HTMLSpanElement>(null);
  const tipRef = useRef<HTMLSpanElement>(null);

  // Centred under the trigger; shifted sideways near the screen edges.
  useClampToViewport(tipRef, open);

  useEffect(() => {
    if (!pinned) return;
    const onPointerDown = (e: PointerEvent) => {
      if (!wrapperRef.current?.contains(e.target as Node)) setPinned(false);
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setPinned(false);
    };
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [pinned]);

  return (
    <span
      ref={wrapperRef}
      className={`relative inline-flex ${className}`}
      // Phones report a tap as the mouse entering, and never leaving until the
      // next tap elsewhere; for tap-to-open triggers only a real mouse hovers.
      onMouseEnter={openOnTap ? undefined : () => setHover(true)}
      onMouseLeave={openOnTap ? undefined : () => setHover(false)}
      onPointerEnter={openOnTap ? (e) => setHover(e.pointerType === "mouse") : undefined}
      onPointerLeave={openOnTap ? () => setHover(false) : undefined}
      // A tap also focuses a tap-to-open trigger; only keyboard focus opens it,
      // so a second tap or Escape can close it.
      onFocusCapture={(e) => setFocused(!openOnTap || e.target.matches(":focus-visible"))}
      onBlurCapture={() => setFocused(false)}
      onKeyDown={
        openOnTap
          ? (e) => {
              if (e.key === "Escape") {
                setPinned(false);
                setFocused(false);
              }
            }
          : undefined
      }
      onClick={
        openOnTap
          ? (e) => {
              // Inside a <label>, a click would otherwise also focus the field.
              e.preventDefault();
              setPinned((v) => !v);
            }
          : delayed
            ? () => {
                setHover(false);
                setFocused(false);
              }
            : undefined
      }
    >
      {children}
      {open ? (
        <span
          ref={tipRef}
          role="tooltip"
          className={`animate-v-rise absolute left-1/2 z-50 w-max max-w-[min(16rem,calc(100vw-16px))] -translate-x-1/2 rounded-v-sm border border-v-line bg-white px-3 py-2 font-sans text-xs font-normal normal-case leading-relaxed tracking-normal text-v-fg shadow-[0_12px_34px_rgba(11,11,12,.16)] ${
            side === "top" ? "bottom-[calc(100%+8px)]" : "top-[calc(100%+8px)]"
          } ${delayed ? "[animation-delay:600ms]" : ""}`}
        >
          {text}
        </span>
      ) : null}
    </span>
  );
}

export function InfoTip({ text }: { text: string }) {
  return (
    <Tooltip text={text} openOnTap>
      {/* Isolate from parent typography (e.g. uppercase/tracking mono labels)
          so this always renders like the agent-creation tips. A span, not a
          <button>: InfoTips sit inside field <label>s, where a button would
          become the label's control instead of the field. The ::before widens
          the tap area to 32px without changing the layout. */}
      <span
        role="button"
        tabIndex={0}
        aria-label="More information"
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            e.currentTarget.click();
          }
        }}
        className="relative inline-flex h-4.5 w-4.5 shrink-0 cursor-help items-center justify-center rounded-full border border-v-line font-mono text-[10px] font-normal normal-case leading-none tracking-normal text-v-muted before:absolute before:-inset-[7px] before:content-['']"
      >
        i
      </span>
    </Tooltip>
  );
}
