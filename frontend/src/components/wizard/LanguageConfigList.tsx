"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Input } from "@/components/ui/Field";
import { InfoTip } from "@/components/ui/Tooltip";
import { LanguageAddSearch } from "@/components/wizard/LanguageAddSearch";
import { LanguageCard } from "@/components/wizard/LanguageCard";
import { LanguageSwitchBar } from "@/components/wizard/LanguageSwitchBar";
import { ModelCard } from "@/components/wizard/ModelCard";
import type { StackEditorSection } from "@/components/wizard/LanguageStackEditor";
import { EMPTY_LANGUAGE_STACK, type LanguageStack } from "@/lib/language-stacks";
import type { WizardCatalogs } from "@/lib/use-wizard-catalogs";
import type { LanguagesMap } from "@/lib/catalog-types";

export type LanguageSwitchMode = "lid" | "dls" | "hybrid";

const SWITCH_MODES: { id: LanguageSwitchMode; label: string; needsLid: boolean }[] = [
  { id: "dls", label: "DLS", needsLid: false },
  { id: "lid", label: "Audio LID", needsLid: true },
  { id: "hybrid", label: "Hybrid", needsLid: true },
];

const LID_MIN_SECONDS_MIN = 0.5;
const LID_MIN_SECONDS_MAX = 10;
const LID_MIN_SECONDS_STEP = 0.1;

export interface LanguageConfigListProps {
  langs: string[];
  primaryLang: string;
  languageStacks: Record<string, LanguageStack>;
  activeLang: string;
  onLangsChange: (langs: string[]) => void;
  onPrimaryLangChange: (lang: string) => void;
  onActiveLangChange: (lang: string) => void;
  onStackChange: (lang: string, patch: Partial<LanguageStack>) => void;
  switchMode?: LanguageSwitchMode;
  onSwitchModeChange?: (mode: LanguageSwitchMode) => void;
  lidMinSeconds?: number;
  onLidMinSecondsChange?: (seconds: number) => void;
  catalogs: WizardCatalogs;
  selectableLanguages: LanguagesMap;
  stackSections?: StackEditorSection[];
  allowMultipleExpanded?: boolean;
  disabled?: boolean;
  /** Show Audio LID and Hybrid only when the LID slot is deployed. */
  lidDeployed?: boolean;
  /** The agent's greeting. When passed, each voice gets a play button that speaks it. */
  welcome?: string;
}

/**
 * Language search, full cards when in view, compact fixed switch bar on scroll,
 * and model stack card for the active language.
 */
export function LanguageConfigList({
  langs,
  primaryLang,
  languageStacks,
  activeLang,
  onLangsChange,
  onPrimaryLangChange,
  onActiveLangChange,
  onStackChange,
  switchMode = "dls",
  onSwitchModeChange,
  lidMinSeconds = 1.0,
  onLidMinSecondsChange,
  catalogs,
  selectableLanguages,
  stackSections = ["stt", "llm", "tts"],
  disabled,
  lidDeployed = false,
  welcome,
}: LanguageConfigListProps) {
  const switchOptions = SWITCH_MODES.filter((opt) => !opt.needsLid || lidDeployed);
  const showLidMinSeconds =
    (switchMode === "lid" || switchMode === "hybrid") && !!onLidMinSecondsChange;
  const resolvedPrimary = langs.includes(primaryLang) ? primaryLang : (langs[0] ?? "");
  const prevLangCountRef = useRef(langs.length);
  const cardsRef = useRef<HTMLDivElement>(null);
  const [compactBar, setCompactBar] = useState(false);
  const [barBox, setBarBox] = useState({ top: 0, left: 0, width: 0 });
  const editingLang = langs.includes(activeLang) ? activeLang : resolvedPrimary;
  const activeStack = languageStacks[editingLang] ?? EMPTY_LANGUAGE_STACK;
  const showCompactBar = compactBar && langs.length > 1;

  useEffect(() => {
    const prev = prevLangCountRef.current;
    prevLangCountRef.current = langs.length;

    if (langs.length === 0) return;

    if (langs.length === 1 && langs[0] && activeLang !== langs[0]) {
      onActiveLangChange(langs[0]);
      return;
    }

    if (!langs.includes(activeLang)) {
      onActiveLangChange(resolvedPrimary);
      return;
    }

    if (langs.length > prev) {
      const added = langs[langs.length - 1];
      if (added) onActiveLangChange(added);
    }
  }, [langs, activeLang, resolvedPrimary, onActiveLangChange]);

  useEffect(() => {
    const cards = cardsRef.current;
    if (!cards || langs.length < 2) {
      setCompactBar(false);
      return;
    }

    const scrollRoot =
      cards.closest("[data-wizard-scroll]") ?? cards.closest(".overflow-y-auto");

    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry) setCompactBar(!entry.isIntersecting);
      },
      { root: scrollRoot, threshold: 0 },
    );

    observer.observe(cards);
    return () => observer.disconnect();
  }, [langs.length]);

  useEffect(() => {
    const cards = cardsRef.current;
    if (!cards) return;

    const scrollRoot = cards.closest("[data-wizard-scroll]") ?? cards.closest(".overflow-y-auto");

    const syncBarBox = () => {
      if (!scrollRoot) return;
      const scrollRect = scrollRoot.getBoundingClientRect();
      const nav = document.querySelector("[data-section-nav]");
      const navRect = nav?.getBoundingClientRect();
      setBarBox({
        top: scrollRect.top,
        left: navRect?.left ?? scrollRect.left,
        width: navRect?.width ?? scrollRect.width,
      });
    };

    syncBarBox();
    window.addEventListener("resize", syncBarBox);

    return () => {
      window.removeEventListener("resize", syncBarBox);
    };
  }, []);

  const selectLanguage = useCallback(
    (lang: string) => {
      if (lang !== activeLang) onActiveLangChange(lang);
    },
    [activeLang, onActiveLangChange],
  );

  const removeLanguage = useCallback(
    (lang: string) => {
      if (!langs.includes(lang)) return;
      onLangsChange(langs.filter((id) => id !== lang));
    },
    [langs, onLangsChange],
  );

  const addLanguage = useCallback(
    (id: string) => {
      if (langs.includes(id)) return;
      onLangsChange([...langs, id]);
    },
    [langs, onLangsChange],
  );

  const makePrimary = useCallback(
    (lang: string) => {
      if (lang === resolvedPrimary) return;
      onPrimaryLangChange(lang);
    },
    [resolvedPrimary, onPrimaryLangChange],
  );

  return (
    <section className="flex flex-col gap-4 rounded-v-md border border-v-line bg-white p-5">
      {langs.length > 1 ? (
        <div
          className={[
            "fixed z-30 overflow-hidden border-b border-v-line bg-white/95 shadow-[0_2px_8px_rgba(11,11,12,0.06)] backdrop-blur-md transition-[transform,opacity] duration-300 ease-[cubic-bezier(0.4,0,0.2,1)] supports-[backdrop-filter]:bg-white/90",
            showCompactBar
              ? "translate-y-0 opacity-100"
              : "pointer-events-none -translate-y-full opacity-0",
          ].join(" ")}
          style={{ top: barBox.top, left: barBox.left, width: barBox.width }}
          data-testid="language-compact-bar"
        >
          <div className="w-full px-[34px] py-2">
            <LanguageSwitchBar
              langs={langs}
              primaryLang={resolvedPrimary}
              activeLang={editingLang}
              languages={catalogs.languages}
              onSelect={selectLanguage}
              onMakePrimary={makePrimary}
              disabled={disabled}
            />
          </div>
        </div>
      ) : null}

      <header className="flex items-center gap-2">
        <span className="text-[14.5px] font-semibold">Languages</span>
        <InfoTip text="The primary language opens the call. Each language keeps its own STT, TTS, and LLM when switching mid-call." />
      </header>

      {langs.length > 1 && onSwitchModeChange ? (
        <div className="flex flex-col gap-2" data-testid="language-switch-mode">
          <div className="flex items-center gap-2">
            <span className="text-[13px] font-medium text-v-ink">Language switching</span>
            <InfoTip text="DLS lets the model switch when the user asks. Audio LID switches from speech before STT. Hybrid runs both: LID can switch from speech, and a later DLS decision overrides to the language DLS names (no-op if already on it)." />
          </div>
          <div
            role="radiogroup"
            aria-label="Language switching"
            className="inline-flex w-fit rounded-v-sm border border-v-line bg-v-soft/40 p-0.5"
          >
            {switchOptions.map((opt) => {
              const selected = switchMode === opt.id;
              return (
                <button
                  key={opt.id}
                  type="button"
                  role="radio"
                  aria-checked={selected}
                  disabled={disabled}
                  onClick={() => onSwitchModeChange(opt.id)}
                  className={[
                    "rounded-[5px] px-3 py-1.5 text-[12.5px] font-medium transition-colors",
                    selected
                      ? "bg-white text-v-ink shadow-sm"
                      : "text-v-muted hover:text-v-ink",
                    disabled ? "cursor-not-allowed opacity-60" : "",
                  ].join(" ")}
                >
                  {opt.label}
                </button>
              );
            })}
          </div>
          {showLidMinSeconds ? (
            <label
              className="flex max-w-xs flex-col gap-1.5"
              data-testid="lid-min-seconds"
            >
              <span className="flex items-center gap-1.5 text-[13px] font-medium text-v-ink">
                LID min speech
                <InfoTip text="Audio LID only runs after the user speaks at least this many seconds. Shorter utterances keep the current language." />
              </span>
              <div className="flex items-center gap-2">
                <Input
                  type="number"
                  min={LID_MIN_SECONDS_MIN}
                  max={LID_MIN_SECONDS_MAX}
                  step={LID_MIN_SECONDS_STEP}
                  value={lidMinSeconds}
                  disabled={disabled}
                  aria-label="Minimum speech seconds for LID"
                  className="w-24"
                  onChange={(e) => {
                    const next = Number(e.target.value);
                    if (!Number.isFinite(next)) return;
                    onLidMinSecondsChange(
                      Math.min(
                        LID_MIN_SECONDS_MAX,
                        Math.max(LID_MIN_SECONDS_MIN, next),
                      ),
                    );
                  }}
                />
                <span className="text-[12.5px] text-v-muted">seconds</span>
              </div>
            </label>
          ) : null}
        </div>
      ) : null}

      <LanguageAddSearch
        languages={selectableLanguages}
        selected={langs}
        onAdd={addLanguage}
        disabled={!!disabled || !!catalogs.loading || !!catalogs.languagesLoading}
      />

      {langs.length === 0 ? (
        <p className="text-sm font-light text-v-muted">
          Pick at least one language. Tap the crown on a badge to set it as primary.
        </p>
      ) : null}

      {langs.length > 0 ? (
        <>
          <div ref={cardsRef} className="border-b border-v-line pb-3.5" data-testid="language-badge-bar">
            <p className="mb-2.5 text-[11px] font-medium uppercase tracking-[.12em] text-v-muted">
              Settings for
              {langs.length > 1 ? (
                <span className="ml-1.5 font-normal normal-case tracking-normal text-v-muted">
                  — tap a language to edit its stack
                </span>
              ) : null}
            </p>
            <div className="flex flex-wrap gap-2.5" role="tablist" aria-label="Configured languages">
              {langs.map((lang) => (
                <LanguageCard
                  key={lang}
                  lang={lang}
                  isPrimary={lang === resolvedPrimary}
                  selected={lang === editingLang}
                  onSelect={() => selectLanguage(lang)}
                  onMakePrimary={() => makePrimary(lang)}
                  onRemove={() => removeLanguage(lang)}
                  languages={catalogs.languages}
                  disabled={disabled}
                />
              ))}
            </div>
          </div>

          {editingLang ? (
            <ModelCard
              lang={editingLang}
              stack={activeStack}
              catalogs={catalogs}
              onStackChange={(patch) => onStackChange(editingLang, patch)}
              sections={stackSections}
              catalogsLoading={catalogs.loading && activeLang === editingLang}
              welcome={welcome}
            />
          ) : null}
        </>
      ) : null}

      {!catalogs.loading && !catalogs.languagesLoading && Object.keys(selectableLanguages).length === 0 ? (
        <p className="text-xs font-light text-v-muted">
          No configured STT/TTS provider declares language support — add one under Integrations first.
        </p>
      ) : null}
    </section>
  );
}
