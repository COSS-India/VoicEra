"use client";

import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { ArrowLeft, ArrowRight, BookOpen, Check, Plug, Sparkles, type LucideIcon } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { LogoMark } from "@/components/ui/VoicEraMark";
import { usePermissions } from "@/components/PermissionsProvider";
import { SITE_LINKS } from "@/lib/site-links";
import type {
  WalkthroughArrowFrom,
  WalkthroughCardPlacement,
  WalkthroughStep,
  WalkthroughTargetAnchor,
} from "./types";

interface Rect {
  top: number;
  left: number;
  width: number;
  height: number;
  right: number;
  bottom: number;
}

function toRect(r: DOMRect): Rect {
  return {
    top: r.top,
    left: r.left,
    width: r.width,
    height: r.height,
    right: r.right,
    bottom: r.bottom,
  };
}

interface Point {
  x: number;
  y: number;
}

const EASE_OUT = [0.22, 1, 0.36, 1] as const;

/** Below the app shell's md breakpoint the step card docks to a screen edge. */
const NARROW_QUERY = "(max-width: 767px)";

function subscribeNarrow(onChange: () => void) {
  const mq = window.matchMedia(NARROW_QUERY);
  mq.addEventListener("change", onChange);
  return () => mq.removeEventListener("change", onChange);
}

function useNarrowScreen() {
  return useSyncExternalStore(
    subscribeNarrow,
    () => window.matchMedia(NARROW_QUERY).matches,
    () => false,
  );
}

function isOffScreen(r: DOMRect) {
  return (
    r.width === 0 ||
    r.height === 0 ||
    r.bottom <= 0 ||
    r.right <= 0 ||
    r.top >= window.innerHeight ||
    r.left >= window.innerWidth
  );
}

function clamp(value: number, min: number, max: number) {
  return Math.min(Math.max(value, min), max);
}

function cardArrowOrigin(card: Rect, anchor: WalkthroughArrowFrom): Point {
  switch (anchor) {
    case "logo":
      return { x: card.left + 26, y: card.top + 26 };
    case "left":
      return { x: card.left, y: card.top + card.height * 0.42 };
    case "top":
      return { x: card.left + card.width * 0.34, y: card.top };
    case "bottom-left":
      return { x: card.left + 18, y: card.top + card.height - 14 };
    default:
      return { x: card.left + card.width / 2, y: card.top + card.height / 2 };
  }
}

function targetArrowPoint(spotlight: Rect, anchor: WalkthroughTargetAnchor): Point {
  switch (anchor) {
    case "left-edge":
      return {
        x: spotlight.right - 4,
        y: spotlight.top + spotlight.height * 0.46,
      };
    case "top-center":
      return {
        x: spotlight.left + spotlight.width * 0.55,
        y: spotlight.top + 6,
      };
    case "bottom-center":
      return {
        x: spotlight.left + spotlight.width / 2,
        y: spotlight.bottom + 14,
      };
    case "center":
    default:
      return {
        x: spotlight.left + spotlight.width / 2,
        y: spotlight.top + spotlight.height / 2,
      };
  }
}

function curvedPath(from: Point, to: Point, bow = 0.2) {
  const dx = to.x - from.x;
  const dy = to.y - from.y;
  const dist = Math.hypot(dx, dy) || 1;
  const nx = -dy / dist;
  const ny = dx / dist;
  const offset = dist * bow;

  const c1 = {
    x: from.x + dx * 0.32 + nx * offset * 1.15,
    y: from.y + dy * 0.32 + ny * offset * 1.15,
  };
  const c2 = {
    x: to.x - dx * 0.22 + nx * offset * 0.9,
    y: to.y - dy * 0.22 + ny * offset * 0.9,
  };

  return `M ${from.x} ${from.y} C ${c1.x} ${c1.y}, ${c2.x} ${c2.y}, ${to.x} ${to.y}`;
}

/** Sample evenly spaced points along an SVG path for dot rendering. */
function samplePathDots(pathD: string, spacing: number): Point[] {
  if (typeof document === "undefined") return [];
  const el = document.createElementNS("http://www.w3.org/2000/svg", "path");
  el.setAttribute("d", pathD);
  const length = el.getTotalLength();
  if (!length) return [];

  const pts: Point[] = [];
  for (let dist = spacing; dist < length - spacing * 0.6; dist += spacing) {
    const p = el.getPointAtLength(dist);
    pts.push({ x: p.x, y: p.y });
  }
  return pts;
}

const DOT_RADIUS = 2.8;
const DOT_SPACING = 14;

function computeCardPosition(
  target: Rect,
  cardW: number,
  cardH: number,
  placement: WalkthroughCardPlacement = "right-of-target",
): { top: number; left: number } {
  const margin = 36;
  const pad = 16;
  const vw = window.innerWidth;
  const vh = window.innerHeight;

  let top: number;
  let left: number;

  switch (placement) {
    case "right-of-target":
      left = target.right + margin;
      top = target.top + target.height * 0.34 - cardH * 0.25;
      break;
    case "below-target":
      left = target.left + target.width * 0.08;
      top = target.bottom + margin;
      break;
    case "bottom-right":
      left = vw - cardW - pad - 48;
      top = vh * 0.52 - cardH * 0.15;
      break;
    case "above-target":
      left = target.right + 72;
      top = vh * 0.44 - cardH / 2;
      break;
    default:
      left = target.right + margin;
      top = target.top + target.height / 2 - cardH / 2;
  }

  return {
    left: clamp(left, pad, vw - cardW - pad),
    top: clamp(top, pad, vh - cardH - pad),
  };
}

function TourArrow({
  from,
  to,
  bow,
  stepKey,
  reduceMotion,
}: {
  from: Point;
  to: Point;
  bow: number;
  stepKey: string;
  reduceMotion: boolean | null;
}) {
  const path = curvedPath(from, to, bow);
  const dots = useMemo(() => samplePathDots(path, DOT_SPACING), [path]);
  const spring = reduceMotion
    ? { duration: 0.01 }
    : { type: "spring" as const, stiffness: 280, damping: 30 };

  return (
    <svg
      className="pointer-events-none fixed inset-0 z-[97]"
      aria-hidden
      width="100%"
      height="100%"
    >
      {dots.map((dot, index) => (
        <motion.circle
          key={`${stepKey}-dot-${index}`}
          cx={dot.x}
          cy={dot.y}
          r={DOT_RADIUS}
          fill="var(--v-accent)"
          initial={reduceMotion ? false : { opacity: 0, scale: 0 }}
          animate={{ opacity: 1, scale: 1 }}
          transition={
            reduceMotion
              ? { duration: 0.01 }
              : {
                  opacity: { duration: 0.22, ease: EASE_OUT, delay: 0.1 + index * 0.03 },
                  scale: {
                    type: "spring",
                    stiffness: 480,
                    damping: 26,
                    delay: 0.1 + index * 0.03,
                  },
                }
          }
        />
      ))}
      {/* Origin pin */}
      <motion.g
        initial={false}
        animate={{ x: from.x, y: from.y }}
        transition={spring}
      >
        <motion.circle
          cx={0}
          cy={0}
          r="5.5"
          fill="var(--v-accent)"
          initial={reduceMotion ? false : { scale: 0, opacity: 0 }}
          animate={{ scale: 1, opacity: 1 }}
          transition={{
            scale: reduceMotion
              ? { duration: 0.01 }
              : { type: "spring", stiffness: 420, damping: 24, delay: 0.18 },
            opacity: { duration: 0.2, delay: 0.15 },
          }}
        />
        <motion.circle
          cx={0}
          cy={0}
          r="2"
          fill="white"
          initial={reduceMotion ? false : { opacity: 0 }}
          animate={{ opacity: 1 }}
          transition={{ duration: 0.2, delay: 0.22 }}
        />
      </motion.g>

      {/* Target pin */}
      <motion.g
        initial={false}
        animate={{ x: to.x, y: to.y }}
        transition={spring}
      >
        <motion.circle
          cx={0}
          cy={0}
          r="8"
          fill="var(--v-fg)"
          initial={reduceMotion ? false : { scale: 0, opacity: 0 }}
          animate={{ scale: 1, opacity: 1 }}
          transition={{
            scale: reduceMotion
              ? { duration: 0.01 }
              : { type: "spring", stiffness: 420, damping: 24, delay: 0.42 },
            opacity: { duration: 0.2, delay: 0.38 },
          }}
        />
        <motion.circle
          cx={0}
          cy={0}
          r="3"
          fill="white"
          initial={reduceMotion ? false : { opacity: 0 }}
          animate={{ opacity: 1 }}
          transition={{ duration: 0.2, delay: 0.46 }}
        />
      </motion.g>
    </svg>
  );
}

const contentVariants = {
  enter: (direction: number) => ({
    opacity: 0,
    x: direction > 0 ? 14 : -14,
    filter: "blur(2px)",
  }),
  center: {
    opacity: 1,
    x: 0,
    filter: "blur(0px)",
  },
  exit: (direction: number) => ({
    opacity: 0,
    x: direction > 0 ? -10 : 10,
    filter: "blur(2px)",
  }),
};

/** The brand band across the top of the centred cards (sign-in's blue). */
function HeroBand({ children, reduceMotion }: { children: React.ReactNode; reduceMotion: boolean | null }) {
  return (
    <div className="relative overflow-hidden bg-[linear-gradient(152deg,#14121a_0%,#1e40af_58%,#3b82f6_100%)] bg-[length:220%_220%] px-7 pb-7 pt-6 text-white animate-v-grad motion-reduce:animate-none">
      <span
        aria-hidden
        className="pointer-events-none absolute -right-[120px] -top-[150px] size-[380px] rounded-full bg-[radial-gradient(circle,rgba(96,165,250,.45)_0%,rgba(96,165,250,0)_68%)]"
      />
      <motion.div
        className="relative flex flex-col gap-4"
        initial={reduceMotion ? false : { opacity: 0, y: 10 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.45, ease: EASE_OUT, delay: 0.08 }}
      >
        {children}
      </motion.div>
    </div>
  );
}

/** Intro: what the tour covers, as a roadmap of the chapters. */
function IntroCard({
  step,
  steps,
  reduceMotion,
  onStart,
  onSkip,
  primaryRef,
}: {
  step: WalkthroughStep;
  steps: WalkthroughStep[];
  reduceMotion: boolean | null;
  onStart: () => void;
  onSkip: () => void;
  primaryRef: React.RefObject<HTMLButtonElement | null>;
}) {
  const chapters = steps.filter((s) => s.roadmap);
  return (
    <>
      <HeroBand reduceMotion={reduceMotion}>
        <span className="flex items-center gap-2.5">
          <LogoMark size={28} white />
          <span className="text-[16px] font-semibold tracking-tight">VoicEra</span>
          <span className="rounded-full px-2 py-0.5 text-[11px] font-medium text-white/80 ring-1 ring-white/30">Sandbox</span>
        </span>
        <h2 id="walkthrough-title" className="m-0 text-[28px] font-extrabold leading-[1.1] tracking-[-.6px]">
          {step.title}
        </h2>
        <p className="m-0 max-w-[46ch] text-[14.5px] font-light leading-relaxed text-white/80">{step.body}</p>
      </HeroBand>

      <div className="px-5 pb-2 pt-6 sm:px-7">
        <span className="font-mono text-[10.5px] font-semibold uppercase tracking-[.16em] text-v-muted">The tour</span>
        <ol
          className="relative m-0 mt-4 flex list-none flex-col gap-3 p-0 sm:grid sm:gap-0"
          style={{ gridTemplateColumns: `repeat(${chapters.length}, minmax(0, 1fr))` }}
        >
          <span aria-hidden className="absolute left-[10%] right-[10%] top-[21px] hidden border-t-2 border-dashed border-v-line-strong sm:block" />
          {chapters.map((c, i) => {
            const Icon = c.icon;
            return (
              <motion.li
                key={c.id}
                className="relative flex items-center gap-3 sm:flex-col sm:gap-2 sm:text-center"
                initial={reduceMotion ? false : { opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.4, ease: EASE_OUT, delay: 0.18 + i * 0.07 }}
              >
                <span className="relative flex size-[44px] items-center justify-center rounded-[14px] border border-v-line bg-white text-v-accent shadow-[0_6px_16px_-10px_rgba(20,22,26,.35)]">
                  {Icon ? <Icon className="size-[19px]" strokeWidth={1.9} aria-hidden /> : null}
                  <span className="absolute -right-1.5 -top-1.5 flex size-[18px] items-center justify-center rounded-full bg-v-fg font-mono text-[9.5px] font-semibold text-white">
                    {i + 1}
                  </span>
                </span>
                <span className="text-[12.5px] font-semibold leading-tight text-v-fg">{c.roadmap}</span>
              </motion.li>
            );
          })}
        </ol>
        <p className="m-0 mt-5 text-[12.5px] text-v-muted">Then your sandbox limits and your account.</p>
      </div>

      <div className="mt-4 flex items-center justify-between gap-3 border-t border-v-line px-7 py-4">
        <button
          type="button"
          onClick={onSkip}
          className="cursor-pointer text-[13px] font-medium text-v-muted transition-colors duration-[120ms] hover:text-v-fg"
        >
          Skip for now
        </button>
        <Button ref={primaryRef} variant="dark" size="sm" onClick={onStart}>
          Start the tour
          <ArrowRight className="size-4" strokeWidth={2.2} aria-hidden />
        </Button>
      </div>
    </>
  );
}

/** Finish: three ways to carry on, building first. */
function FinishCard({
  step,
  reduceMotion,
  onBack,
  onClose,
  onFinishTo,
  primaryRef,
}: {
  step: WalkthroughStep;
  reduceMotion: boolean | null;
  onBack: () => void;
  onClose: () => void;
  onFinishTo: (href: string) => void;
  primaryRef: React.RefObject<HTMLButtonElement | null>;
}) {
  const { can, loaded } = usePermissions();
  const allowed = (p: string) => !loaded || can(p);
  const tiles: { icon: LucideIcon; title: string; note: string; href: string; primary?: boolean }[] = [
    ...(allowed("agents:write")
      ? [{ icon: Sparkles, title: "Build your first agent", note: "From a prompt or a package", href: "/new-agent", primary: true }]
      : []),
    ...(allowed("integrations:read")
      ? [{ icon: Plug, title: "Connect Plivo", note: "Call from your own numbers", href: "/integrations" }]
      : []),
    { icon: BookOpen, title: "Read the docs", note: "Guides and the API", href: SITE_LINKS.docs.href },
  ];
  return (
    <>
      <HeroBand reduceMotion={reduceMotion}>
        <span className="relative flex size-12 items-center justify-center">
          {reduceMotion ? null : (
            <motion.span
              aria-hidden
              className="absolute inset-0 rounded-full border-2 border-[#4ade80]"
              animate={{ scale: [1, 1.6], opacity: [0.7, 0] }}
              transition={{ duration: 1.8, repeat: Infinity, ease: "easeOut" }}
            />
          )}
          <span className="relative flex size-12 items-center justify-center rounded-full bg-white text-[#15803d]">
            <Check className="size-6" strokeWidth={2.6} aria-hidden />
          </span>
        </span>
        <h2 id="walkthrough-title" className="m-0 text-[28px] font-extrabold leading-[1.1] tracking-[-.6px]">
          {step.title}
        </h2>
        <p className="m-0 max-w-[48ch] text-[14.5px] font-light leading-relaxed text-white/80">{step.body}</p>
      </HeroBand>

      <div className={`grid gap-3 px-7 pt-6 ${tiles.length === 3 ? "sm:grid-cols-3" : "sm:grid-cols-2"}`}>
        {tiles.map((t, i) => (
          <motion.button
            key={t.title}
            ref={t.primary || (i === 0 && !tiles.some((x) => x.primary)) ? primaryRef : undefined}
            type="button"
            onClick={() => onFinishTo(t.href)}
            initial={reduceMotion ? false : { opacity: 0, y: 10 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.4, ease: EASE_OUT, delay: 0.16 + i * 0.07 }}
            className={`group flex cursor-pointer flex-col items-start gap-3 rounded-[16px] p-4 text-left transition-[transform,box-shadow,border-color] duration-200 hover:-translate-y-0.5 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-v-accent ${
              t.primary
                ? "bg-v-accent text-white shadow-[0_16px_32px_-14px_rgba(31,78,232,.75)]"
                : "border border-v-line bg-white text-v-fg hover:border-v-line-strong hover:shadow-[0_12px_26px_-16px_rgba(20,22,26,.4)]"
            }`}
          >
            <span
              className={`flex size-9 items-center justify-center rounded-[11px] ${t.primary ? "bg-white/15 text-white" : "bg-v-pale text-v-accent"}`}
            >
              <t.icon className="size-[18px]" strokeWidth={1.9} aria-hidden />
            </span>
            <span className="flex w-full items-end justify-between gap-2">
              <span className="flex flex-col gap-0.5">
                <span className="text-[14px] font-semibold leading-snug">{t.title}</span>
                <span className={`text-[12px] ${t.primary ? "text-white/75" : "text-v-muted"}`}>{t.note}</span>
              </span>
              <ArrowRight
                className={`size-4 shrink-0 transition-transform group-hover:translate-x-0.5 ${t.primary ? "text-white" : "text-v-muted"}`}
                strokeWidth={2.2}
                aria-hidden
              />
            </span>
          </motion.button>
        ))}
      </div>

      <div className="mt-6 flex items-center justify-between gap-3 border-t border-v-line px-7 py-4">
        <Button variant="outline" size="sm" onClick={onBack}>
          <ArrowLeft className="size-4" strokeWidth={2.2} aria-hidden />
          Back
        </Button>
        <button
          type="button"
          onClick={onClose}
          className="cursor-pointer text-[13px] font-medium text-v-muted transition-colors duration-[120ms] hover:text-v-fg"
        >
          Close
        </button>
      </div>
    </>
  );
}

export function WalkthroughOverlay({
  step,
  steps,
  stepNumber,
  totalSteps,
  onAdvance,
  onBack,
  onSkip,
  onFinishTo,
}: {
  step: WalkthroughStep;
  steps: WalkthroughStep[];
  stepNumber: number;
  totalSteps: number;
  onAdvance: () => void;
  onBack: () => void;
  onSkip: () => void;
  onFinishTo: (href: string) => void;
}) {
  const targetId = step.target;
  // A target that never shows up (say, the agent list of an empty workspace):
  // the step is shown centred instead of waiting for it.
  const [missingFor, setMissingFor] = useState<string | null>(null);
  const centred = step.presentation === "intro" || step.presentation === "finish";
  const isIntro = centred || !targetId || missingFor === step.id;
  const reduceMotion = useReducedMotion();
  const narrow = useNarrowScreen();

  const cardRef = useRef<HTMLDivElement>(null);
  const primaryRef = useRef<HTMLButtonElement>(null);
  const prevStepRef = useRef(stepNumber);
  const direction = stepNumber >= prevStepRef.current ? 1 : -1;

  const [targetRect, setTargetRect] = useState<Rect | null>(null);
  const [cardRect, setCardRect] = useState<Rect | null>(null);
  const [cardPos, setCardPos] = useState<{ top: number; left: number } | null>(null);

  useEffect(() => {
    prevStepRef.current = stepNumber;
  }, [stepNumber]);

  useEffect(() => {
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = previousOverflow;
    };
  }, []);

  // Keyboard: → or Enter for next, ← for back, Esc to close the tour.
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      const el = e.target as HTMLElement | null;
      if (el && (el.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName))) return;
      if (e.key === "Escape") onSkip();
      else if (e.key === "ArrowRight") onAdvance();
      else if (e.key === "ArrowLeft") onBack();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onAdvance, onBack, onSkip]);

  // Focus the main action on each step, so Enter and screen readers follow.
  useEffect(() => {
    const id = window.setTimeout(() => primaryRef.current?.focus({ preventScroll: true }), 120);
    return () => window.clearTimeout(id);
  }, [step.id]);

  useEffect(() => {
    if (isIntro) {
      setTargetRect(null);
      setCardRect(null);
      return;
    }

    const since = Date.now();
    function measure() {
      const el = document.querySelector(`[data-tour="${targetId}"]`);
      // No boxes at all means a hidden ancestor (the desktop rail on a phone),
      // so it won't appear by waiting.
      const hidden = el !== null && el.getClientRects().length === 0;
      const rect = el?.getBoundingClientRect();
      if (!rect || hidden || isOffScreen(rect)) {
        setTargetRect(null);
        if (hidden || Date.now() - since > 1600) setMissingFor(step.id);
        return;
      }
      setTargetRect(toRect(rect));
    }

    measure();
    const id = window.setInterval(measure, 400);
    window.addEventListener("resize", measure);
    window.addEventListener("scroll", measure, true);
    return () => {
      window.clearInterval(id);
      window.removeEventListener("resize", measure);
      window.removeEventListener("scroll", measure, true);
    };
  }, [isIntro, targetId, step.id]);

  useLayoutEffect(() => {
    const el = cardRef.current;
    if (!el) return;

    function measureCard() {
      const el = cardRef.current;
      if (!el) return;
      const r = el.getBoundingClientRect();

      if (isIntro) {
        const top = window.innerHeight / 2 - r.height / 2;
        const left = window.innerWidth / 2 - r.width / 2;
        const rect = toRect(r);
        rect.top = top;
        rect.left = left;
        rect.right = left + r.width;
        rect.bottom = top + r.height;
        setCardPos({ top, left });
        setCardRect(rect);
        return;
      }

      if (!targetRect) return;

      const pad = 6;
      const spotlight: Rect = {
        top: targetRect.top - pad,
        left: targetRect.left - pad,
        width: targetRect.width + pad * 2,
        height: targetRect.height + pad * 2,
        right: targetRect.right + pad,
        bottom: targetRect.bottom + pad,
      };

      const pos = computeCardPosition(spotlight, r.width, r.height, step.cardPlacement ?? "right-of-target");
      const rect = toRect(r);
      rect.top = pos.top;
      rect.left = pos.left;
      rect.right = pos.left + r.width;
      rect.bottom = pos.top + r.height;
      setCardPos(pos);
      setCardRect(rect);
    }

    measureCard();
    window.addEventListener("resize", measureCard);
    return () => window.removeEventListener("resize", measureCard);
  }, [isIntro, targetRect, stepNumber, step.cardPlacement]);

  const fade = reduceMotion ? { duration: 0.01 } : { duration: 0.38, ease: EASE_OUT };
  const spring = reduceMotion
    ? { duration: 0.01 }
    : { type: "spring" as const, stiffness: 260, damping: 32, mass: 0.9 };
  const contentTransition = reduceMotion ? { duration: 0.01 } : { duration: 0.32, ease: EASE_OUT };

  const pad = 6;
  const spotlight = targetRect
    ? {
        top: targetRect.top - pad,
        left: targetRect.left - pad,
        width: targetRect.width + pad * 2,
        height: targetRect.height + pad * 2,
        right: targetRect.right + pad,
        bottom: targetRect.bottom + pad,
      }
    : null;

  const docked = narrow && !isIntro;
  // Docked opposite the target, so the card never covers what it points at.
  const dockTop = docked && spotlight !== null && spotlight.top + spotlight.height / 2 > window.innerHeight / 2;
  const arrow =
    cardRect && spotlight && !docked
      ? {
          from: cardArrowOrigin(cardRect, step.arrowFrom ?? "left"),
          to: targetArrowPoint(spotlight, step.targetAnchor ?? "center"),
          bow: step.arrowBow ?? 0.2,
        }
      : null;

  const next = steps[stepNumber];
  const nextLabel = !next
    ? "Finish"
    : next.presentation === "finish"
      ? "Finish"
      : next.roadmap
        ? `Next: ${next.roadmap}`
        : "Next";
  const cardReady = isIntro ? true : docked ? Boolean(targetRect) : Boolean(cardPos && targetRect);
  const Icon = step.icon;
  const wide = centred;
  const backdrop = "rgba(12,14,24,0.6)";

  return (
    <motion.div
      className="pointer-events-none fixed inset-0 z-[95]"
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      exit={{ opacity: 0 }}
      transition={fade}
    >
      <AnimatePresence mode="sync">
        {isIntro ? (
          <motion.div
            key="intro-backdrop"
            className="pointer-events-auto absolute inset-0 backdrop-blur-[3px]"
            style={{ background: backdrop }}
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={fade}
          />
        ) : spotlight ? (
          // The dim as four panels around the target (a huge box-shadow or an
          // SVG mask doesn't paint reliably everywhere).
          <motion.div
            key="spotlight-backdrop"
            className="absolute inset-0"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0, transition: { duration: 0.22, ease: EASE_OUT } }}
            transition={fade}
          >
            {[
              { top: 0, left: 0, right: 0, height: Math.max(0, spotlight.top) },
              { top: spotlight.bottom, left: 0, right: 0, bottom: 0 },
              { top: spotlight.top, left: 0, width: Math.max(0, spotlight.left), height: spotlight.height },
              { top: spotlight.top, left: spotlight.right, right: 0, height: spotlight.height },
            ].map((panel, i) => (
              <span
                key={i}
                className="absolute transition-all duration-300 ease-out motion-reduce:transition-none"
                style={{ ...panel, background: backdrop }}
              />
            ))}
            <span
              className="absolute rounded-v-lg ring-2 ring-white transition-all duration-300 ease-out motion-reduce:transition-none"
              style={{ top: spotlight.top, left: spotlight.left, width: spotlight.width, height: spotlight.height }}
            />
          </motion.div>
        ) : (
          <motion.div
            key="loading-backdrop"
            className="absolute inset-0"
            style={{ background: backdrop }}
            initial={{ opacity: 0 }}
            animate={{ opacity: 0.45 }}
            exit={{ opacity: 0 }}
            transition={fade}
          />
        )}
      </AnimatePresence>

      {/* A soft pulse around the spotlit item, so the eye finds it. */}
      {spotlight && !isIntro && !reduceMotion ? (
        <motion.span
          key={`pulse-${step.id}`}
          aria-hidden
          className="pointer-events-none absolute rounded-v-lg border-2 border-v-accent"
          style={{ top: spotlight.top, left: spotlight.left, width: spotlight.width, height: spotlight.height }}
          initial={{ opacity: 0, scale: 1 }}
          animate={{ opacity: [0.8, 0], scale: [1, 1.12] }}
          transition={{ duration: 1.6, repeat: Infinity, ease: "easeOut", delay: 0.5 }}
        />
      ) : null}

      <div
        className={
          isIntro
            ? "pointer-events-none fixed inset-0 z-[96] flex items-center justify-center overflow-y-auto px-4 py-6"
            : "pointer-events-none fixed inset-0 z-[96]"
        }
      >
        <motion.div
          key={step.id}
          ref={cardRef}
          role="dialog"
          aria-modal="true"
          aria-labelledby="walkthrough-title"
          className={`pointer-events-auto overflow-hidden border border-v-line bg-white shadow-[0_30px_80px_-20px_rgba(11,11,12,0.45)] ${
            docked
              ? `inset-x-3 max-h-[calc(100dvh-24px-env(safe-area-inset-top)-env(safe-area-inset-bottom))] overflow-y-auto overscroll-contain rounded-[20px] ${
                  dockTop ? "top-[calc(12px+env(safe-area-inset-top))]" : "bottom-[calc(12px+env(safe-area-inset-bottom))]"
                }`
              : wide
                ? "w-[min(600px,calc(100vw-32px))] rounded-[24px]"
                : "w-[min(392px,calc(100vw-32px))] rounded-[20px]"
          } ${isIntro ? "relative" : "absolute"}`}
          initial={
            reduceMotion
              ? false
              : isIntro || docked
                ? { opacity: 0, y: 18, scale: 0.97 }
                : { opacity: 0, y: 18, scale: 0.97, top: cardPos?.top ?? 0, left: cardPos?.left ?? 0 }
          }
          animate={
            isIntro
              ? { opacity: 1, y: 0, scale: 1 }
              : docked
                ? { opacity: cardReady ? 1 : 0, y: 0, scale: 1 }
                : { opacity: cardReady ? 1 : 0, y: 0, scale: 1, top: cardPos?.top ?? 0, left: cardPos?.left ?? 0 }
          }
          transition={{
            opacity: { ...fade, delay: reduceMotion ? 0 : 0.1 },
            y: { ...spring, delay: reduceMotion ? 0 : 0.1 },
            scale: { ...spring, delay: reduceMotion ? 0 : 0.1 },
            top: spring,
            left: spring,
          }}
          style={!isIntro && !docked && !cardPos ? { visibility: "hidden", top: 0, left: 0 } : undefined}
        >
          {step.presentation === "intro" ? (
            <IntroCard
              step={step}
              steps={steps}
              reduceMotion={reduceMotion}
              onStart={onAdvance}
              onSkip={onSkip}
              primaryRef={primaryRef}
            />
          ) : step.presentation === "finish" ? (
            <FinishCard
              step={step}
              reduceMotion={reduceMotion}
              onBack={onBack}
              onClose={onSkip}
              onFinishTo={onFinishTo}
              primaryRef={primaryRef}
            />
          ) : (
            <div className="p-5">
              <AnimatePresence mode="wait" custom={direction}>
                <motion.div
                  key={step.id}
                  custom={direction}
                  variants={reduceMotion ? undefined : contentVariants}
                  initial={reduceMotion ? false : "enter"}
                  animate="center"
                  exit={reduceMotion ? undefined : "exit"}
                  transition={contentTransition}
                >
                  <div className="flex items-center justify-between gap-3">
                    <span className="inline-flex items-center gap-2.5">
                      <span className="flex size-9 items-center justify-center rounded-[11px] bg-v-accent text-white shadow-[0_8px_18px_-8px_rgba(31,78,232,.8)]">
                        {Icon ? <Icon className="size-[18px]" strokeWidth={2} aria-hidden /> : null}
                      </span>
                      {step.chapter ? (
                        <span className="font-mono text-[10.5px] font-semibold uppercase tracking-[.16em] text-v-accent">
                          {step.chapter}
                        </span>
                      ) : null}
                    </span>
                    <span className="font-mono text-[11px] tabular-nums text-v-muted">
                      {stepNumber} / {totalSteps}
                    </span>
                  </div>
                  <h3 id="walkthrough-title" className="m-0 mt-4 text-[19px] font-extrabold leading-snug tracking-[-.35px] text-v-fg">
                    {step.title}
                  </h3>
                  <p className="m-0 mt-2 text-[13.5px] font-light leading-relaxed text-v-muted">{step.body}</p>
                  {step.points?.length ? (
                    <ul className="m-0 mt-4 flex list-none flex-col gap-2 rounded-[14px] bg-v-soft p-3">
                      {step.points.map((pt) => (
                        <li key={pt} className="flex items-start gap-2.5 text-[13px] leading-snug text-v-body">
                          <span className="mt-px flex size-[18px] shrink-0 items-center justify-center rounded-full bg-v-accent text-white">
                            <Check className="size-3" strokeWidth={3} aria-hidden />
                          </span>
                          {pt}
                        </li>
                      ))}
                    </ul>
                  ) : null}
                </motion.div>
              </AnimatePresence>

              <div className="mt-5 flex items-center gap-1" aria-hidden>
                {Array.from({ length: totalSteps }).map((_, i) => (
                  <span
                    key={i}
                    className={`h-1 flex-1 rounded-full transition-colors duration-300 ${
                      i < stepNumber ? "bg-v-accent" : "bg-v-line"
                    }`}
                  />
                ))}
              </div>

              <div className="mt-4 flex items-center justify-between gap-3">
                <button
                  type="button"
                  onClick={onSkip}
                  className="cursor-pointer text-[13px] font-medium text-v-muted transition-colors duration-[120ms] hover:text-v-fg"
                >
                  Skip tour
                </button>
                <div className="flex items-center gap-2">
                  {stepNumber > 1 ? (
                    <Button variant="outline" size="sm" onClick={onBack} aria-label="Back">
                      <ArrowLeft className="size-4" strokeWidth={2.2} aria-hidden />
                    </Button>
                  ) : null}
                  <Button ref={primaryRef} variant="dark" size="sm" onClick={onAdvance}>
                    {nextLabel}
                    <ArrowRight className="size-4" strokeWidth={2.2} aria-hidden />
                  </Button>
                </div>
              </div>
              <p className="m-0 mt-3 hidden text-[11px] text-v-dim sm:block">
                <kbd className="font-mono">←</kbd> <kbd className="font-mono">→</kbd> to move · <kbd className="font-mono">Esc</kbd> to close
              </p>
            </div>
          )}
        </motion.div>
      </div>

      {arrow && !isIntro ? (
        <TourArrow from={arrow.from} to={arrow.to} bow={arrow.bow} stepKey={step.id} reduceMotion={reduceMotion} />
      ) : null}
    </motion.div>
  );
}
