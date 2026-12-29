"use client";

import { useRef } from "react";
import { useRouter, useSearchParams } from "next/navigation";

const VIEWS = [
  { id: "calls", label: "Calls" },
  { id: "sla", label: "SLA" },
] as const;

type View = (typeof VIEWS)[number]["id"];

export function TelemetryViewSwitch({ view }: { view: View }) {
  const router = useRouter();
  const searchParams = useSearchParams();
  const buttons = useRef<Partial<Record<View, HTMLButtonElement | null>>>({});

  function select(next: View) {
    if (next === view) return;
    const params = new URLSearchParams(searchParams.toString());
    if (next === "sla") params.set("view", "sla");
    else params.delete("view");
    const query = params.toString();
    router.replace(query ? `/telemetry?${query}` : "/telemetry");
    buttons.current[next]?.focus();
  }

  return (
    <div
      role="radiogroup"
      aria-label="Telemetry view"
      onKeyDown={(event) => {
        if (event.key !== "ArrowRight" && event.key !== "ArrowLeft") return;
        event.preventDefault();
        const index = VIEWS.findIndex((item) => item.id === view);
        const delta = event.key === "ArrowRight" ? 1 : -1;
        const next = VIEWS[(index + delta + VIEWS.length) % VIEWS.length];
        select(next.id);
      }}
      className="ml-auto inline-flex shrink-0 rounded-v-md border border-v-line bg-v-soft p-1"
    >
      {VIEWS.map((item) => {
        const selected = view === item.id;
        return (
          <button
            key={item.id}
            ref={(node) => {
              buttons.current[item.id] = node;
            }}
            type="button"
            role="radio"
            aria-checked={selected}
            tabIndex={selected ? 0 : -1}
            onClick={() => select(item.id)}
            className={`cursor-pointer rounded-v-sm px-3.5 py-1.5 text-[13px] font-medium transition-colors ${
              selected
                ? "bg-v-panel text-v-fg shadow-[var(--v-shadow-card)]"
                : "text-v-muted hover:text-v-fg"
            }`}
          >
            {item.label}
          </button>
        );
      })}
    </div>
  );
}
