"use client";

import { Button } from "@/components/ui/Button";
import { Select } from "@/components/ui/Select";
import { todayIso, type DatePreset } from "@/lib/history-filters";

const PRESET_LABELS: Record<DatePreset, string> = {
  all: "All time",
  today: "Today",
  "7d": "Last 7 days",
  "30d": "Last 30 days",
  custom: "Custom range",
};

const ALL_PRESETS: DatePreset[] = ["all", "today", "7d", "30d", "custom"];

const dateInputClass =
  "h-9 rounded-v-lg border border-v-line-strong bg-white px-3.5 text-xs text-v-fg transition-colors duration-[120ms] hover:border-v-accent focus:border-v-accent focus:outline-none";

interface HistoryDateFilterProps {
  preset: DatePreset;
  draftFrom: string;
  draftTo: string;
  canApply: boolean;
  onPresetChange: (preset: DatePreset) => void;
  onDraftFromChange: (from: string) => void;
  onDraftToChange: (to: string) => void;
  onApply: () => void;
  /** Presets offered, in order. Defaults to all of them. */
  presets?: DatePreset[];
  /** Earliest selectable From date (YYYY-MM-DD), e.g. to cap the range length. */
  fromMin?: string;
  /** Latest selectable To date (YYYY-MM-DD); defaults to today. */
  toMax?: string;
}

/** Date preset + custom from/to drafts. Filtering only happens after Apply. */
export function HistoryDateFilter({
  preset,
  draftFrom,
  draftTo,
  canApply,
  onPresetChange,
  onDraftFromChange,
  onDraftToChange,
  onApply,
  presets = ALL_PRESETS,
  fromMin,
  toMax,
}: HistoryDateFilterProps) {
  const max = todayIso();

  return (
    <div className="flex shrink-0 flex-wrap items-center gap-2">
      <span className="text-[13px] font-medium text-v-body">Date</span>
      <Select
        size="sm"
        aria-label="Date range"
        className="!h-9 !py-0"
        value={preset}
        onChange={(e) => onPresetChange(e.target.value as DatePreset)}
      >
        {presets.map((p) => (
          <option key={p} value={p}>
            {PRESET_LABELS[p]}
          </option>
        ))}
      </Select>
      {preset === "custom" ? (
        <>
          <input
            type="date"
            aria-label="From date"
            value={draftFrom}
            min={fromMin}
            max={draftTo || max}
            onChange={(e) => onDraftFromChange(e.target.value)}
            className={dateInputClass}
          />
          <span className="text-xs text-v-muted">to</span>
          <input
            type="date"
            aria-label="To date"
            value={draftTo}
            min={draftFrom || undefined}
            max={toMax ?? max}
            onChange={(e) => onDraftToChange(e.target.value)}
            className={dateInputClass}
          />
          <Button size="sm" disabled={!canApply} onClick={onApply}>
            Apply
          </Button>
        </>
      ) : null}
    </div>
  );
}
