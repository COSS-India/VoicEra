"use client";

import { useRef, useState } from "react";
import { ArrowLeft, ArrowRight, Check, ChevronDown, FileUp, Globe, Library, Monitor, Plus, Search, Smartphone, Trash2, X } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Input, Textarea } from "@/components/ui/Field";
import { Spinner } from "@/components/ui/Spinner";
import {
  addLinkSource,
  canCall,
  uploadSource,
  type AddedSource,
  type DemoAnswers,
  type DemoCardRow,
  type DemoSector,
  type DemoSources,
  type DemoTemplate,
  type TryAllowance,
  type TryCatalogue,
} from "@/lib/api/try-agent";
import { COPY, jobOf } from "@/lib/demo-copy";
import { UsageMeter } from "@/components/try/TrialUsage";

const FIRST_LANGUAGES = 6;
const MAX_LANGUAGES = 3;
const MAX_SURVEY_QUESTIONS = 8;

/** Everything the visitor has answered so far. */
export interface Setup {
  templateId: string;
  sectorId: string | null;
  topic: string;
  /** The language it opens the call in. */
  language: string | null;
  /** More languages it follows the caller into. */
  extraLanguages: string[];
  sampleKnowledge: boolean;
  /** Sample cards the visitor unticked. */
  excludedCards: string[];
  added: AddedSource[];
  announcement: string;
  audience: string;
  reminder: string;
  ifCantMakeIt: "reschedule" | "helpline";
  /** null = the suggested set. */
  surveyQuestions: string[] | null;
  /** null = every complaint type. */
  complaintFlows: string[] | null;
  /** Guides: the services it walks people through. */
  serviceCardIds: string[];
}

export function newSetup(templateId: string): Setup {
  return {
    templateId,
    sectorId: null,
    topic: "",
    language: null,
    extraLanguages: [],
    sampleKnowledge: true,
    excludedCards: [],
    added: [],
    announcement: "",
    audience: "",
    reminder: "",
    ifCantMakeIt: "reschedule",
    surveyQuestions: null,
    complaintFlows: null,
    serviceCardIds: [],
  };
}

/** Sample cards the agent will load (none when sample knowledge is off). */
export function keptCards(s: Setup, sources: DemoSources): number {
  if (!s.sampleKnowledge) return 0;
  const ids = (sources.cards.items ?? sources.cards.preview).map((c) => c.card_id);
  return Math.max(0, sources.cards.count - ids.filter((id) => s.excludedCards.includes(id)).length);
}

/** The visitor kept something for the agent to answer from. */
function hasKnowledge(s: Setup, sources: DemoSources): boolean {
  return keptCards(s, sources) > 0 || s.added.length > 0;
}

/** The answers the server builds the agent from (ids only, plus the visitor's own text). */
export function toAnswers(s: Setup): DemoAnswers | null {
  if (!s.sectorId || !s.language) return null;
  const job = s.templateId;
  return {
    template_id: s.templateId,
    sector_id: s.sectorId,
    language: s.language,
    ...(s.extraLanguages.length ? { extra_languages: s.extraLanguages } : {}),
    ...(s.topic.trim() ? { topic: s.topic.trim() } : {}),
    sample_knowledge: s.sampleKnowledge,
    ...(s.sampleKnowledge && s.excludedCards.length ? { excluded_cards: s.excludedCards } : {}),
    source_ids: s.added.map((a) => a.source_id),
    ...(job === "T-INFORM" ? { announcement: s.announcement.trim(), audience: s.audience.trim() } : {}),
    ...(job === "T-REMIND" ? { reminder: s.reminder.trim(), if_cant_make_it: s.ifCantMakeIt } : {}),
    ...(job === "T-COLLECT" && s.surveyQuestions ? { survey_questions: s.surveyQuestions.map((q) => q.trim()).filter(Boolean) } : {}),
    ...(job === "T-RESOLVE" && s.complaintFlows ? { complaint_flows: s.complaintFlows } : {}),
    ...(job === "T-GUIDE" && s.serviceCardIds.length ? { service_card_id: s.serviceCardIds[0], service_card_ids: s.serviceCardIds } : {}),
  };
}

/** Back link, "TEMPLATE · Question n of 3", the progress bar, the question and its note, the primary action. */
/** Department, knowledge, language, and how to take the test call. */
const QUESTIONS = 4;

function QuestionFrame({
  index,
  template,
  title,
  note,
  backLabel = "Back",
  onBack,
  action,
  children,
}: {
  index: 1 | 2 | 3 | 4;
  template: DemoTemplate;
  title: string;
  note: string;
  backLabel?: string;
  onBack: () => void;
  action: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <section className="mx-auto flex w-full max-w-[760px] flex-col px-4 pb-16 pt-10 sm:px-6 sm:pt-14 animate-v-rise">
      <div className="flex items-center justify-between gap-3">
        <button type="button" onClick={onBack} className="inline-flex items-center gap-1.5 text-[14px] text-v-muted-2 hover:text-v-fg">
          <ArrowLeft className="size-4" strokeWidth={1.9} />
          {backLabel}
        </button>
        <span className="text-right font-mono text-[10.5px] font-semibold uppercase tracking-[.14em] text-v-muted-2">
          {template.name} · Question {index} of {QUESTIONS}
        </span>
      </div>
      <div className="mt-4 grid grid-cols-4 gap-2" aria-hidden="true">
        {[1, 2, 3, 4].map((n) => (
          <span key={n} className={`h-1 rounded-full ${n <= index ? "bg-v-accent" : "bg-v-track"}`} />
        ))}
      </div>
      <h1 className="m-0 mt-8 text-[28px] font-semibold leading-tight tracking-tight sm:text-[34px]">{title}</h1>
      <p className="m-0 mt-2 text-[15px] font-light text-v-muted-2">{note}</p>
      <div className="mt-7">{children}</div>
      <div className="mt-8 flex justify-end">{action}</div>
    </section>
  );
}

function choiceClass(on: boolean) {
  return `flex w-full flex-col items-start gap-0.5 rounded-v-xl bg-white px-5 py-4 text-left transition-colors ${
    on ? "border-2 border-v-fg px-[19px] py-[15px]" : "border border-v-line hover:border-v-line-strong"
  }`;
}

function NextButton({ disabled, onClick, label = "Next" }: { disabled: boolean; onClick: () => void; label?: string }) {
  return (
    <Button disabled={disabled} onClick={onClick}>
      {label}
      <ArrowRight className="size-4" strokeWidth={2} />
    </Button>
  );
}

function Eyebrow({ children }: { children: React.ReactNode }) {
  return <span className="font-mono text-[10.5px] font-semibold uppercase tracking-[.14em] text-v-muted-2">{children}</span>;
}

// --- Q1: what is it about ----------------------------------------------------------------

export function SectorQuestion({
  template,
  sectors,
  setup,
  onSetup,
  onBack,
  onNext,
  backLabel = "Templates",
}: {
  template: DemoTemplate;
  sectors: DemoSector[];
  setup: Setup;
  onSetup: (patch: Partial<Setup>) => void;
  onBack: () => void;
  onNext: () => void;
  /** "Packages" in the sandbox's Package Builder. */
  backLabel?: string;
}) {
  const job = jobOf(template.job);
  const field = COPY[job].field;
  const key: "announcement" | "reminder" | "topic" = job === "INFORM" ? "announcement" : job === "REMIND" ? "reminder" : "topic";
  const value = setup[key];
  const ready = Boolean(setup.sectorId) && (!field.required || value.trim().length > 0);

  return (
    <QuestionFrame
      index={1}
      template={template}
      title={template.q1}
      note="Pick a sector, or describe it in your own words."
      backLabel={backLabel}
      onBack={onBack}
      action={<NextButton disabled={!ready} onClick={onNext} />}
    >
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
        {sectors.map((s) => {
          const on = setup.sectorId === s.sector_id;
          return (
            <button
              key={s.sector_id}
              type="button"
              aria-pressed={on}
              title={s.description}
              onClick={() => onSetup({ sectorId: s.sector_id })}
              className={choiceClass(on)}
            >
              <span className="flex items-center gap-1.5 text-[16px] font-semibold leading-snug">
                {s.name}
                {on ? <Check className="size-4" strokeWidth={2.6} /> : null}
              </span>
            </button>
          );
        })}
      </div>
      <label className="mt-7 flex flex-col gap-2 text-[14px] font-semibold">
        {field.label}
        {field.long ? (
          <Textarea rows={3} maxLength={key === "announcement" ? 700 : 300} value={value} onChange={(e) => onSetup({ [key]: e.target.value })} placeholder={field.placeholder} />
        ) : (
          <Input maxLength={160} value={value} onChange={(e) => onSetup({ [key]: e.target.value })} placeholder={field.placeholder} />
        )}
      </label>
      {field.required && setup.sectorId && !value.trim() ? (
        <p className="m-0 mt-2 text-[13px] text-v-muted-2">This one is needed: the agent says only what you write here.</p>
      ) : null}
    </QuestionFrame>
  );
}

// --- Q2: what should it know ---------------------------------------------------------------

function StatusTag({ status }: { status: string }) {
  return <span className={`text-[12.5px] ${status === "Verified" ? "text-v-ok-ink" : "text-v-warn-ink"}`}>{status}</span>;
}

const FIRST_TOPICS = 6;
const MAX_OWN_SOURCES = 3;

/** A small on/off switch. */
function Switch({ on, onChange, label }: { on: boolean; onChange: (on: boolean) => void; label: string }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={label}
      onClick={() => onChange(!on)}
      className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors ${on ? "bg-v-accent" : "bg-v-line-strong"}`}
    >
      <span className={`inline-block size-5 rounded-full bg-white shadow-sm transition-transform ${on ? "translate-x-[22px]" : "translate-x-0.5"}`} />
    </button>
  );
}

const plural = (word: string) => (/s$/i.test(word) ? word : `${word}s`);

/** A colour per kind of document, so the grid scans at a glance. */
const DOC_TONES: Record<string, { sheet: string; band: string; ink: string }> = {
  Benefit: { sheet: "#eaf0ff", band: "#1f4ee8", ink: "#1f4ee8" },
  FAQ: { sheet: "#fff4e5", band: "#d98324", ink: "#a96a16" },
  Service: { sheet: "#e6f6ef", band: "#0f9d6b", ink: "#0b7a53" },
};
const OTHER_TONE = { sheet: "#f1eee8", band: "#6b7280", ink: "#4c5460" };
const toneOf = (kind: string) => DOC_TONES[kind] ?? OTHER_TONE;

/** A small document: a page with a folded corner, a coloured band and a few lines. */
function DocGlyph({ kind, label, muted = false }: { kind: string; label?: string; muted?: boolean }) {
  const t = muted ? OTHER_TONE : toneOf(kind);
  return (
    <span className="relative inline-flex shrink-0" aria-hidden="true">
      <svg width="34" height="42" viewBox="0 0 34 42" fill="none">
        <path d="M3 1h20l10 10v28a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V3a2 2 0 0 1 2-2Z" fill={t.sheet} stroke={t.band} strokeOpacity=".35" />
        <path d="M23 1v8a2 2 0 0 0 2 2h8" fill="#fff" stroke={t.band} strokeOpacity=".35" />
        <rect x="6" y="17" width="16" height="2.4" rx="1.2" fill={t.band} fillOpacity=".55" />
        <rect x="6" y="22.5" width="21" height="2.4" rx="1.2" fill={t.band} fillOpacity=".3" />
        <rect x="6" y="28" width="13" height="2.4" rx="1.2" fill={t.band} fillOpacity=".3" />
      </svg>
      {label ? (
        <span className="absolute -bottom-1 -left-1 rounded-[4px] px-1 py-px font-mono text-[8px] font-bold uppercase tracking-[.06em] text-white" style={{ background: t.band }}>
          {label}
        </span>
      ) : null}
    </span>
  );
}

/** The tab of documents that suit the use case; the others are named after a type. */
const SUGGESTED = "suggested";

/** The sector's built-in knowledge as a grid of documents: all in by default,
 * tap one to leave it out. It opens on the ones suggested for the use case. Tabs
 * filter by kind (Benefit, FAQ, Service…), a search box narrows them, and
 * Select all / Deselect all act on what's showing. */
function TopicChips({
  cards,
  suggestedIds,
  excluded,
  collapsed,
  onExcluded,
}: {
  cards: DemoCardRow[];
  suggestedIds: string[];
  excluded: string[];
  collapsed: boolean;
  onExcluded: (ids: string[]) => void;
}) {
  const [open, setOpen] = useState(!collapsed);
  const [all, setAll] = useState(false);
  const suggested = suggestedIds.flatMap((id) => cards.find((c) => c.card_id === id) ?? []);
  const hasSuggested = suggested.length > 0 && suggested.length < cards.length;
  const [kind, setKind] = useState<string>(hasSuggested ? SUGGESTED : "all");
  const [query, setQuery] = useState("");
  const search = (text: string) => {
    if (!query && kind === SUGGESTED) setKind("all"); // a search starts from every document
    setQuery(text);
  };
  const toggle = (id: string) => onExcluded(excluded.includes(id) ? excluded.filter((x) => x !== id) : [...excluded, id]);
  const kinds = Array.from(new Set(cards.map((c) => c.type))).map((t) => ({ type: t, count: cards.filter((c) => c.type === t).length }));
  const q = query.trim().toLowerCase();
  const inTab = kind === SUGGESTED ? suggested : cards.filter((c) => kind === "all" || c.type === kind);
  const visible = inTab.filter((c) => !q || c.title.toLowerCase().includes(q));
  const narrowed = (kind !== "all" && kind !== SUGGESTED) || Boolean(q);
  const shown = all || narrowed ? visible : visible.slice(0, FIRST_TOPICS);
  const visibleIds = visible.map((c) => c.card_id);
  const allOn = visibleIds.every((id) => !excluded.includes(id));
  const allOff = visibleIds.every((id) => excluded.includes(id));
  const selected = cards.filter((c) => !excluded.includes(c.card_id)).length;
  const scope = q ? "shown" : kind === SUGGESTED ? SUGGESTED : narrowed ? plural(kind).toLowerCase() : "";
  const othersUsed = selected - suggested.filter((c) => !excluded.includes(c.card_id)).length;

  if (!open) {
    return (
      <button type="button" onClick={() => setOpen(true)} className="inline-flex items-center gap-1.5 self-start text-[14px] font-semibold text-v-accent hover:text-v-accent-deep">
        Choose documents
        <ChevronDown className="size-4" strokeWidth={2} />
      </button>
    );
  }

  const tab = (id: string, label: string, count: number) => (
    <button
      key={id}
      type="button"
      role="tab"
      aria-selected={kind === id}
      onClick={() => setKind(id)}
      className={`inline-flex shrink-0 items-center gap-1.5 rounded-full px-3 py-1 text-[12.5px] font-semibold transition-colors ${
        kind === id ? "bg-v-fg text-white" : "text-v-muted-2 hover:bg-v-soft hover:text-v-fg"
      }`}
    >
      {label}
      <span className={`tabular-nums ${kind === id ? "text-white/70" : "text-v-muted"}`}>{count}</span>
    </button>
  );

  return (
    <div className="flex flex-col gap-3.5">
      <div className="flex flex-col gap-2.5 sm:flex-row sm:items-center sm:justify-between">
        <div role="tablist" aria-label="Filter documents by kind" className="scrollbar-hide -mx-1 flex gap-1 overflow-x-auto px-1 sm:flex-wrap">
          {hasSuggested ? tab(SUGGESTED, "Suggested", suggested.length) : null}
          {tab("all", "All", cards.length)}
          {kinds.length > 1 ? kinds.map((k) => tab(k.type, plural(k.type), k.count)) : null}
        </div>
        {cards.length > FIRST_TOPICS ? (
          <label className="relative block sm:w-[200px] sm:shrink-0">
            <span className="sr-only">Search documents</span>
            <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-v-muted" strokeWidth={2} />
            <input
              type="search"
              value={query}
              onChange={(e) => search(e.target.value)}
              placeholder="Search documents"
              className="h-8 w-full rounded-full border border-v-line bg-white pl-8 pr-3 text-[13px] outline-none transition-colors placeholder:text-v-dim focus:border-v-accent"
            />
          </label>
        ) : null}
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 border-y border-v-hairline py-2">
        <span className="text-[12.5px] text-v-muted-2">
          <span className="font-semibold tabular-nums text-v-fg">{selected}</span> of {cards.length} selected
          <span className="hidden text-v-muted sm:inline"> · tap a document to leave it out</span>
        </span>
        <span className="flex items-center gap-1">
          <button
            type="button"
            disabled={allOn || !visible.length}
            onClick={() => onExcluded(excluded.filter((id) => !visibleIds.includes(id)))}
            className="rounded-full px-2.5 py-1 text-[12.5px] font-semibold text-v-accent transition-colors hover:bg-v-pale disabled:text-v-dim disabled:hover:bg-transparent"
          >
            Select all{scope ? ` ${scope}` : ""}
          </button>
          <span className="text-v-line-strong" aria-hidden="true">
            |
          </span>
          <button
            type="button"
            disabled={allOff || !visible.length}
            onClick={() => onExcluded(Array.from(new Set([...excluded, ...visibleIds])))}
            className="rounded-full px-2.5 py-1 text-[12.5px] font-semibold text-v-muted-2 transition-colors hover:bg-v-soft hover:text-v-fg disabled:text-v-dim disabled:hover:bg-transparent"
          >
            Deselect all{scope ? ` ${scope}` : ""}
          </button>
        </span>
      </div>

      {shown.length ? (
        <ul className="m-0 grid list-none grid-cols-1 gap-2.5 p-0 sm:grid-cols-2">
          {shown.map((c) => {
            const on = !excluded.includes(c.card_id);
            const partlyVerified = c.status !== "Verified";
            return (
              <li key={c.card_id}>
                <button
                  type="button"
                  aria-pressed={on}
                  title={`${c.title} · ${c.type} · ${c.status}`}
                  onClick={() => toggle(c.card_id)}
                  className={`group relative flex h-full w-full items-start gap-3 rounded-[12px] border p-3 pr-9 text-left transition-[border-color,background-color,box-shadow,opacity] ${
                    on
                      ? "border-v-line bg-white hover:border-v-accent/50 hover:shadow-[0_6px_18px_-12px_rgba(31,78,232,.45)]"
                      : "border-dashed border-v-line-strong bg-v-surface-sunk opacity-60 hover:opacity-90"
                  }`}
                >
                  <DocGlyph kind={c.type} muted={!on} />
                  <span className="flex min-w-0 flex-col gap-1 pt-0.5">
                    <span className={`line-clamp-2 text-[13.5px] font-semibold leading-snug ${on ? "text-v-fg" : "text-v-muted-2"}`}>{c.title}</span>
                    <span className="flex items-center gap-1.5 text-[11.5px] text-v-muted">
                      <span className="font-mono text-[10px] font-semibold uppercase tracking-[.08em]" style={{ color: on ? toneOf(c.type).ink : undefined }}>
                        {c.type}
                      </span>
                      <span aria-hidden="true">·</span>
                      <span className={partlyVerified ? "text-v-warning-deep" : ""}>{partlyVerified ? "Partly verified" : "Verified"}</span>
                    </span>
                  </span>
                  <span
                    className={`absolute right-2.5 top-2.5 flex size-5 items-center justify-center rounded-full transition-colors ${
                      on ? "bg-v-accent text-white" : "border-[1.5px] border-v-line-strong bg-white text-transparent group-hover:text-v-muted"
                    }`}
                    aria-hidden="true"
                  >
                    <Check className="size-3" strokeWidth={3} />
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      ) : (
        <p className="m-0 text-[13px] text-v-muted">No documents match &ldquo;{query}&rdquo;.</p>
      )}

      <div className="flex flex-wrap items-center justify-between gap-3 text-[12.5px] text-v-muted">
        {!narrowed && visible.length > FIRST_TOPICS ? (
          <button type="button" onClick={() => setAll((v) => !v)} className="font-semibold text-v-accent hover:text-v-accent-deep">
            {all ? "Show fewer" : `Show all ${visible.length} ${kind === SUGGESTED ? "suggested " : ""}documents`}
          </button>
        ) : null}
        {kind === SUGGESTED && !q && othersUsed > 0 ? (
          <span>
            Suggested for this use case. The agent also uses {othersUsed} other {othersUsed === 1 ? "document" : "documents"}, listed under All.
          </span>
        ) : null}
      </div>
    </div>
  );
}

/** What the agent answers from: the visitor's own documents or website links
 * (optional, kept for the session only), then the sector's built-in knowledge
 * base (on by default, shown as documents). */
function KnowledgePanel({
  sector,
  sources,
  setup,
  onSetup,
  compact,
}: {
  sector: DemoSector;
  sources: DemoSources;
  setup: Setup;
  onSetup: (patch: Partial<Setup>) => void;
  compact?: boolean;
}) {
  const fileRef = useRef<HTMLInputElement>(null);
  const [linkOpen, setLinkOpen] = useState(false);
  const [link, setLink] = useState("");
  const [busy, setBusy] = useState<"" | "upload" | "link">("");
  const [error, setError] = useState("");
  const [dragging, setDragging] = useState(false);
  const rows = sources.cards.items ?? sources.cards.preview;
  const kept = keptCards(setup, sources);
  const flows = sources.flows.length;
  const full = setup.added.length >= MAX_OWN_SOURCES;
  const locked = busy !== "" || full;

  async function add(kind: "upload" | "link", run: () => Promise<AddedSource>) {
    setBusy(kind);
    setError("");
    try {
      const added = await run();
      onSetup({ added: [...setup.added.filter((a) => a.source_id !== added.source_id), added].slice(-MAX_OWN_SOURCES) });
      setLink("");
      setLinkOpen(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't add that.");
    } finally {
      setBusy("");
    }
  }

  const tile = (active: boolean) =>
    `group flex w-full items-start gap-3.5 rounded-v-xl border bg-white px-4 py-4 text-left transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${
      active ? "border-v-accent bg-v-pale/40" : "border-v-line hover:border-v-line-strong"
    }`;

  return (
    <div className="flex flex-col gap-6">
      {/* The visitor's own knowledge */}
      <section aria-label="Add your own knowledge" className="flex flex-col gap-3">
        <div className="flex items-baseline justify-between gap-3">
          <span className="text-[15px] font-semibold">
            Add your own knowledge {setup.sampleKnowledge ? <span className="font-normal text-v-muted">(optional)</span> : null}
          </span>
          <span className="text-[12.5px] text-v-muted">
            {setup.added.length} of {MAX_OWN_SOURCES} added
          </span>
        </div>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <button
            type="button"
            disabled={locked}
            onClick={() => fileRef.current?.click()}
            onDragOver={(e) => {
              e.preventDefault();
              if (!locked) setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragging(false);
              const file = e.dataTransfer.files?.[0];
              if (file && !locked) void add("upload", () => uploadSource(file));
            }}
            className={tile(dragging)}
          >
            <span className="flex size-9 shrink-0 items-center justify-center rounded-[10px] bg-v-soft text-v-muted-2 transition-colors group-hover:bg-v-pale group-hover:text-v-accent">
              {busy === "upload" ? <Spinner light={false} /> : <FileUp className="size-[18px]" strokeWidth={1.9} />}
            </span>
            <span className="flex flex-col gap-0.5">
              <span className="text-[15px] font-semibold">{busy === "upload" ? "Reading it…" : "Upload a document"}</span>
              <span className="text-[13px] text-v-muted-2">Click or drop a PDF, Word or text file</span>
            </span>
          </button>
          <button type="button" disabled={locked} onClick={() => setLinkOpen((v) => !v)} className={tile(linkOpen)}>
            <span className="flex size-9 shrink-0 items-center justify-center rounded-[10px] bg-v-soft text-v-muted-2 transition-colors group-hover:bg-v-pale group-hover:text-v-accent">
              {busy === "link" ? <Spinner light={false} /> : <Globe className="size-[18px]" strokeWidth={1.9} />}
            </span>
            <span className="flex flex-col gap-0.5">
              <span className="text-[15px] font-semibold">{busy === "link" ? "Reading the page…" : "Add a website link"}</span>
              <span className="text-[13px] text-v-muted-2">A public department or scheme page</span>
            </span>
          </button>
        </div>
        <input
          ref={fileRef}
          type="file"
          accept=".pdf,.docx,.txt,application/pdf,text/plain"
          className="hidden"
          onChange={(e) => {
            const file = e.target.files?.[0];
            e.target.value = "";
            if (file) void add("upload", () => uploadSource(file));
          }}
        />
        {linkOpen ? (
          <form
            className="flex gap-2 animate-v-rise"
            onSubmit={(e) => {
              e.preventDefault();
              if (link.trim()) void add("link", () => addLinkSource(link.trim()));
            }}
          >
            <Input type="url" autoFocus value={link} onChange={(e) => setLink(e.target.value)} placeholder="https://… a public page" />
            <Button type="submit" disabled={!link.trim() || busy !== ""}>
              Add
            </Button>
          </form>
        ) : null}
        {error ? (
          <p role="alert" className="m-0 rounded-v-md border border-v-danger-line bg-v-danger-pale px-3.5 py-2.5 text-[13.5px] text-v-danger">
            {error}
          </p>
        ) : null}
        {setup.added.length ? (
          <ul className="m-0 grid list-none grid-cols-1 gap-2.5 p-0 sm:grid-cols-2">
            {setup.added.map((a) => {
              const ext = a.kind === "link" ? "web" : (a.name.split(".").pop() ?? "doc").slice(0, 4);
              return (
                <li key={a.source_id} className="relative flex items-start gap-3 rounded-[12px] border border-v-line bg-white p-3 pr-9 animate-v-rise">
                  <DocGlyph kind="yours" label={ext} />
                  <span className="flex min-w-0 flex-col gap-1 pt-0.5">
                    <span className="line-clamp-2 break-all text-[13.5px] font-semibold leading-snug" title={a.name}>
                      {a.name}
                    </span>
                    <span className="flex items-center gap-1.5 text-[11.5px] text-v-muted">
                      <span className="font-mono text-[10px] font-semibold uppercase tracking-[.08em] text-v-accent">Yours</span>
                      <span aria-hidden="true">·</span>
                      {a.card_count} {a.card_count === 1 ? "section" : "sections"} read
                    </span>
                  </span>
                  <button
                    type="button"
                    aria-label={`Remove ${a.name}`}
                    onClick={() => onSetup({ added: setup.added.filter((x) => x.source_id !== a.source_id) })}
                    className="absolute right-2 top-2 rounded-v-sm p-1 text-v-muted-2 hover:bg-v-soft hover:text-v-fg"
                  >
                    <X className="size-4" strokeWidth={2} />
                  </button>
                </li>
              );
            })}
          </ul>
        ) : null}
        <p className="m-0 text-[12.5px] text-v-muted">Used for this test only, then deleted.</p>
      </section>

      {/* Built-in knowledge base */}
      <section aria-label="Built-in knowledge base" className={`rounded-v-xl border bg-white transition-colors ${setup.sampleKnowledge ? "border-v-line" : "border-dashed border-v-line-strong"}`}>
        <div className="flex items-start gap-3.5 px-5 py-4">
          <span className={`flex size-10 shrink-0 items-center justify-center rounded-[11px] ${setup.sampleKnowledge ? "bg-v-accent text-white" : "bg-v-soft text-v-muted"}`}>
            <Library className="size-[18px]" strokeWidth={1.9} />
          </span>
          <span className="flex min-w-0 flex-1 flex-col gap-0.5">
            <span className="text-[16px] font-semibold">Built-in knowledge base</span>
            <span className="text-[13.5px] text-v-muted-2">
              {setup.sampleKnowledge
                ? `${kept} of ${sources.cards.count} ${sources.cards.count === 1 ? "document" : "documents"} for ${sector.name}${flows ? ` · ${flows} question ${flows === 1 ? "flow" : "flows"}` : ""}`
                : `Off · the agent answers only from what you add above`}
            </span>
          </span>
          <Switch on={setup.sampleKnowledge} onChange={(on) => onSetup({ sampleKnowledge: on })} label="Use the built-in knowledge base" />
        </div>
        {setup.sampleKnowledge && rows.length ? (
          <div className="border-t border-v-line px-5 py-4">
            <TopicChips cards={rows} suggestedIds={sources.cards.suggested ?? []} excluded={setup.excludedCards} collapsed={Boolean(compact)} onExcluded={(excludedCards) => onSetup({ excludedCards })} />
            <p className="m-0 mt-3 text-[12.5px] text-v-muted">Only verified and partly verified documents are included.</p>
          </div>
        ) : null}
      </section>

      {!hasKnowledge(setup, sources) ? (
        <p className="m-0 text-[13.5px] text-v-warn-ink">Add a document or link, or turn on the built-in knowledge base, so the agent has something to answer from.</p>
      ) : null}
    </div>
  );
}

function ServicePicker({ sources, setup, onSetup }: { sources: DemoSources; setup: Setup; onSetup: (patch: Partial<Setup>) => void }) {
  const services = sources.services ?? [];
  const [open, setOpen] = useState<string | null>(null);
  if (!services.length) return <p className="m-0 text-[14.5px] text-v-muted-2">No service cards for this sector yet; the agent will use the sector&apos;s knowledge.</p>;
  const chosen = setup.serviceCardIds;
  const all = services.every((s) => chosen.includes(s.card_id));
  const toggle = (id: string) =>
    onSetup({ serviceCardIds: chosen.includes(id) ? chosen.filter((c) => c !== id) : services.map((s) => s.card_id).filter((c) => c === id || chosen.includes(c)) });
  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <span className="text-[13.5px] text-v-muted-2">
          {!chosen.length ? "Pick one or more" : chosen.length === 1 ? `1 of ${services.length} chosen` : `${chosen.length} of ${services.length} chosen · it asks callers which one they need`}
        </span>
        <button
          type="button"
          onClick={() => onSetup({ serviceCardIds: all ? [] : services.map((s) => s.card_id) })}
          className="inline-flex items-center gap-1.5 rounded-full border border-v-line bg-white px-3.5 py-1.5 text-[13.5px] font-semibold text-v-fg transition-colors hover:border-v-line-strong"
        >
          {all ? <X className="size-3.5" strokeWidth={2.2} /> : <Check className="size-3.5" strokeWidth={2.4} />}
          {all ? "Clear all" : "Select all"}
        </button>
      </div>
      <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
        {services.map((s) => {
          const on = chosen.includes(s.card_id);
          const shown = open === s.card_id;
          const details = (
            [
              ["Steps", s.steps],
              ["Documents", s.documents],
              ["Fee and time", s.fee_and_time],
              ["Where to go", s.where_to_go],
            ] as const
          ).filter(([, v]) => v);
          return (
            <div key={s.card_id} className={`${choiceClass(on)} gap-1 ${shown ? "sm:col-span-2" : ""}`}>
              <button type="button" aria-pressed={on} onClick={() => toggle(s.card_id)} className="flex w-full items-start gap-3 text-left">
                <span
                  aria-hidden
                  className={`mt-[3px] flex size-[18px] shrink-0 items-center justify-center rounded-[5px] border ${on ? "border-v-fg bg-v-fg text-white" : "border-v-line-strong bg-white"}`}
                >
                  {on ? <Check className="size-3" strokeWidth={3} /> : null}
                </span>
                <span className="flex min-w-0 flex-col gap-0.5">
                  <span className="text-[15px] font-semibold leading-snug">{s.title}</span>
                  <StatusTag status={s.status} />
                </span>
              </button>
              {details.length ? (
                <button
                  type="button"
                  aria-expanded={shown}
                  onClick={() => setOpen(shown ? null : s.card_id)}
                  className="ml-[30px] mt-1 inline-flex items-center gap-1 text-[13px] font-semibold text-v-accent hover:text-v-accent-deep"
                >
                  {shown ? "Hide the card" : "See the card"}
                  <ChevronDown className={`size-3.5 transition-transform ${shown ? "rotate-180" : ""}`} strokeWidth={2.2} />
                </button>
              ) : null}
              {shown ? (
                <dl className="m-0 ml-[30px] mt-2 grid self-stretch grid-cols-1 gap-x-6 gap-y-3 border-t border-v-line pt-3 sm:grid-cols-[120px_1fr]">
                  {details.map(([k, v]) => (
                    <div key={k} className="contents">
                      <dt className="text-[13px] text-v-muted-2">{k}</dt>
                      <dd className="m-0 whitespace-pre-line text-[14px] leading-relaxed">{v.replace(/\s(?=\d+\.\s)/g, "\n")}</dd>
                    </div>
                  ))}
                </dl>
              ) : null}
            </div>
          );
        })}
      </div>
    </div>
  );
}

function ComplaintPicker({ sources, setup, onSetup }: { sources: DemoSources; setup: Setup; onSetup: (patch: Partial<Setup>) => void }) {
  const complaints = sources.complaints ?? [];
  const chosen = setup.complaintFlows ?? complaints.map((c) => c.flow_id);
  if (!complaints.length) {
    return (
      <p className="m-0 rounded-v-xl border border-v-line bg-white px-5 py-4 text-[14.5px] text-v-muted-2">
        Every complaint is taken the same way and goes to {sources.helpline ? `the helpline, ${sources.helpline}` : "the department office"}.
      </p>
    );
  }
  return (
    <div className="overflow-hidden rounded-v-xl border border-v-line bg-white">
      {complaints.map((c) => {
        const on = chosen.includes(c.flow_id);
        return (
          <label key={c.flow_id} className="flex cursor-pointer items-start gap-3 border-b border-v-line px-5 py-4 last:border-b-0">
            <input
              type="checkbox"
              checked={on}
              onChange={() => onSetup({ complaintFlows: on ? chosen.filter((f) => f !== c.flow_id) : [...chosen, c.flow_id] })}
              className="mt-1 size-4 accent-[var(--v-fg)]"
            />
            <span className="flex flex-col gap-0.5">
              <span className="text-[15px] font-semibold">{c.name}</span>
              <span className="text-[13.5px] text-v-muted-2">Goes to: {c.goes_to}</span>
            </span>
          </label>
        );
      })}
    </div>
  );
}

function SurveyEditor({ setup, onSetup, suggested }: { setup: Setup; onSetup: (patch: Partial<Setup>) => void; suggested: string[] }) {
  const questions = setup.surveyQuestions ?? suggested;
  const set = (next: string[]) => onSetup({ surveyQuestions: next });
  return (
    <div className="flex flex-col gap-2.5">
      {questions.map((q, i) => (
        <div key={i} className="flex items-center gap-2">
          <span className="w-6 shrink-0 text-right text-[13px] text-v-muted-2">{i + 1}.</span>
          <Input value={q} maxLength={200} onChange={(e) => set(questions.map((x, j) => (j === i ? e.target.value : x)))} aria-label={`Question ${i + 1}`} />
          <button
            type="button"
            aria-label={`Remove question ${i + 1}`}
            disabled={questions.length <= 1}
            onClick={() => set(questions.filter((_, j) => j !== i))}
            className="rounded-v-sm p-2 text-v-muted-2 hover:bg-v-soft hover:text-v-fg disabled:opacity-30"
          >
            <Trash2 className="size-4" strokeWidth={1.9} />
          </button>
        </div>
      ))}
      {questions.length < MAX_SURVEY_QUESTIONS ? (
        <button type="button" onClick={() => set([...questions, ""])} className="ml-8 inline-flex items-center gap-1.5 self-start text-[14px] font-semibold text-v-accent hover:text-v-accent-deep">
          <Plus className="size-4" strokeWidth={2} /> Add a question
        </button>
      ) : null}
    </div>
  );
}

export function KnowledgeQuestion({
  template,
  sector,
  sources,
  setup,
  onSetup,
  onBack,
  onNext,
}: {
  template: DemoTemplate;
  sector: DemoSector;
  sources: DemoSources | null;
  setup: Setup;
  onSetup: (patch: Partial<Setup>) => void;
  onBack: () => void;
  onNext: () => void;
}) {
  const job = jobOf(template.job);
  let body: React.ReactNode = (
    <p className="m-0 flex items-center gap-2 text-[14.5px] text-v-muted-2">
      <Spinner light={false} /> Loading {sector.name} knowledge…
    </p>
  );
  let ready = false;
  if (sources) {
    // Every template answers from knowledge: any document or link the visitor
    // adds, plus the sector's built-in knowledge base (on by default). It is
    // the whole question for a helpline, and comes first for the others.
    const knowledge = <KnowledgePanel sector={sector} sources={sources} setup={setup} onSetup={onSetup} compact={job !== "ANSWER"} />;
    const known = hasKnowledge(setup, sources);
    let part: React.ReactNode = null;
    let partReady = true;
    if (job === "GUIDE") {
      part = <ServicePicker sources={sources} setup={setup} onSetup={onSetup} />;
      partReady = !(sources.services ?? []).length || setup.serviceCardIds.length > 0;
    } else if (job === "RESOLVE") {
      part = <ComplaintPicker sources={sources} setup={setup} onSetup={onSetup} />;
      const offered = (sources.complaints ?? []).length;
      partReady = !offered || (setup.complaintFlows ?? ["all"]).length > 0;
    } else if (job === "INFORM") {
      part = (
        <div className="flex flex-col gap-5">
          <label className="flex flex-col gap-2 text-[14px] font-semibold">
            Who should hear it, and where?
            <Textarea rows={2} maxLength={200} value={setup.audience} onChange={(e) => onSetup({ audience: e.target.value })} placeholder="e.g. Residents of Ward 42" />
          </label>
          <div className="rounded-v-xl bg-v-soft px-5 py-4">
            <Eyebrow>The announcement</Eyebrow>
            <p className="m-0 mt-1.5 text-[15px] leading-relaxed">{setup.announcement}</p>
          </div>
        </div>
      );
    } else if (job === "REMIND") {
      const options = [
        { id: "reschedule" as const, title: "Offer a new date", note: "The agent notes a date that suits them." },
        { id: "helpline" as const, title: "Give the helpline", note: sources.helpline ? `${sources.helpline}` : "The department office" },
      ];
      part = (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          {options.map((o) => (
            <button key={o.id} type="button" aria-pressed={setup.ifCantMakeIt === o.id} onClick={() => onSetup({ ifCantMakeIt: o.id })} className={choiceClass(setup.ifCantMakeIt === o.id)}>
              <span className="flex items-center gap-1.5 text-[16px] font-semibold">
                {o.title} {setup.ifCantMakeIt === o.id ? <Check className="size-4" strokeWidth={2.6} /> : null}
              </span>
              <span className="text-[13.5px] text-v-muted-2">{o.note}</span>
            </button>
          ))}
        </div>
      );
    } else if (job === "CONNECT") {
      const orgs = sources.organisations ?? [];
      part = orgs.length ? (
        <div className="flex flex-col gap-2">
          <p className="m-0 text-[13.5px] text-v-muted-2">The agent asks where the caller is, then names only the ones in their state, government first.</p>
          <ul className="m-0 flex list-none flex-col divide-y divide-v-line rounded-v-xl border border-v-line bg-white p-0">
            {orgs.map((o) => (
              <li key={o.org_id} className="flex items-start justify-between gap-4 px-4 py-3">
                <span className="flex min-w-0 flex-col gap-0.5">
                  <span className="text-[14.5px] font-semibold">{o.name}</span>
                  <span className="text-[13px] text-v-muted-2">
                    {o.org_type} · {o.what_they_do}
                  </span>
                </span>
                <span className="shrink-0 rounded-full bg-v-soft px-2.5 py-0.5 text-[12px] font-semibold text-v-muted-2">{o.states_served.join(", ")}</span>
              </li>
            ))}
          </ul>
        </div>
      ) : (
        <p className="m-0 text-[14px] text-v-muted-2">No organisations are listed for this sector yet: the agent gives the government option and the helpline.</p>
      );
    } else if (job === "COLLECT") {
      const suggested = sources.survey?.questions ?? [];
      part = <SurveyEditor setup={setup} onSetup={onSetup} suggested={suggested} />;
      partReady = (setup.surveyQuestions ?? suggested).some((q) => q.trim());
    }
    body = part ? (
      <div className="flex flex-col gap-10">
        <section aria-label="What it can answer from" className="flex flex-col gap-3">
          <Eyebrow>What it can answer from</Eyebrow>
          {knowledge}
        </section>
        <section aria-label={COPY[job].q2Part ?? template.q2} className="flex flex-col gap-3 border-t border-v-line pt-8">
          <Eyebrow>{COPY[job].q2Part ?? template.q2}</Eyebrow>
          {part}
        </section>
      </div>
    ) : (
      knowledge
    );
    ready = known && partReady;
  }

  return (
    <QuestionFrame
      index={2}
      template={template}
      title={template.q2}
      note={COPY[job].q2Note(sector.name)}
      onBack={onBack}
      action={<NextButton disabled={!ready} onClick={onNext} />}
    >
      {body}
    </QuestionFrame>
  );
}

// --- Q3: which language -------------------------------------------------------------------

export function LanguageQuestion({
  template,
  catalogue,
  selected,
  onChange,
  onBack,
  onNext,
}: {
  template: DemoTemplate;
  catalogue: TryCatalogue;
  /** The picked languages, the one it opens the call in first. */
  selected: string[];
  onChange: (codes: string[]) => void;
  onBack: () => void;
  onNext: () => void;
}) {
  const ready = (code: string) => canCall(catalogue.languages.find((l) => l.code === code));
  const [showAll, setShowAll] = useState(() =>
    selected.some((code) => catalogue.languages.findIndex((l) => l.code === code) >= FIRST_LANGUAGES),
  );
  const shown = showAll ? catalogue.languages : catalogue.languages.slice(0, FIRST_LANGUAGES);
  // A pinned language that can't take test calls yet is dropped on the next pick.
  const picked = selected.filter(ready);
  const selectedReady = picked.length > 0 && picked.length === selected.length;
  const full = picked.length >= MAX_LANGUAGES;
  const noneReady = !catalogue.languages.some(canCall);
  const allReady = catalogue.languages.every(canCall);

  return (
    <QuestionFrame
      index={3}
      template={template}
      title="Which languages should it speak?"
      note={`Pick up to ${MAX_LANGUAGES}. It opens the call in the first and follows callers who switch to another.${allReady ? ` All ${catalogue.languages.length} languages are supported by the fixed voice stack.` : ""}`}
      onBack={onBack}
      action={<NextButton disabled={!selectedReady} onClick={onNext} />}
    >
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
        {shown.map((l) => {
          const callable = canCall(l);
          const on = picked.includes(l.code);
          const opens = on && picked.length > 1 && picked[0] === l.code;
          return (
            <button
              key={l.code}
              type="button"
              lang={l.code}
              aria-pressed={on}
              disabled={!callable || (full && !on)}
              onClick={() => onChange(on ? picked.filter((code) => code !== l.code) : [...picked, l.code])}
              className={`${choiceClass(on)} disabled:cursor-not-allowed disabled:opacity-50 disabled:hover:border-v-line`}
            >
              <span className="flex items-center gap-1.5 text-[19px] font-semibold leading-snug">
                {l.native}
                {on ? <Check className="size-4" strokeWidth={2.6} /> : null}
              </span>
              <span className="text-[14px] text-v-muted-2">
                {l.name}
                {l.beta ? " · beta" : ""}
                {callable ? "" : " · not available yet"}
                {opens ? " · opens the call" : ""}
              </span>
            </button>
          );
        })}
      </div>
      {noneReady ? (
        <p role="status" className="m-0 mt-6 text-[14px] text-v-danger">
          Test calls aren&apos;t available right now. Please check back soon.
        </p>
      ) : null}
      {!showAll && catalogue.languages.length > FIRST_LANGUAGES ? (
        <button type="button" onClick={() => setShowAll(true)} className="mt-6 text-[14px] font-semibold text-v-accent hover:text-v-accent-deep">
          Show all {catalogue.languages.length} languages
        </button>
      ) : null}
    </QuestionFrame>
  );
}

// --- Q4: how to take the test call --------------------------------------------------------

export type Delivery = "browser" | "phone";

/** Browser (the default, over a WebSocket) or the visitor's own phone (over
 * telephony). Before sign-in the phone gets one free call; after sign-in it
 * calls from the sandbox's number. */
export function DeliveryQuestion({
  template,
  delivery,
  onChange,
  phoneAvailable,
  callerId,
  freeCallUsed,
  workspace,
  onBack,
  onNext,
  allowance = null,
}: {
  template: DemoTemplate;
  delivery: Delivery;
  onChange: (d: Delivery) => void;
  phoneAvailable: boolean;
  callerId: string | null;
  freeCallUsed: boolean;
  workspace: boolean;
  onBack: () => void;
  onNext: () => void;
  /** Signed out: the free tries left, shown under each option. */
  allowance?: TryAllowance | null;
}) {
  const phoneNote = !phoneAvailable
    ? "Not set up on this server yet"
    : workspace
      ? `We call you from ${callerId ?? "the sandbox number"} · counts toward today's phone minutes`
      : freeCallUsed
        ? "Your free call is used · sign up free to call again"
        : `Your agent calls your Indian mobile from ${callerId ?? "a VoicEra number"}`;
  const browserLeft = allowance?.browser.left ?? null;
  const browserMeter: Meter | null =
    allowance && !workspace
      ? {
          used: allowance.browser.used,
          limit: allowance.browser.limit,
          label:
            allowance.browser.left > 0
              ? `${allowance.browser.left} of ${allowance.browser.limit} browser tests left today`
              : "Today's browser tests are used · sign up to continue",
          warn: allowance.browser.left <= 0,
        }
      : null;
  const phoneMeter: Meter | null =
    allowance && !workspace && phoneAvailable
      ? {
          used: allowance.phone.used,
          limit: allowance.phone.limit,
          label: allowance.phone.left > 0 ? "1 free phone test · one per person" : "Free phone test used",
          warn: allowance.phone.left <= 0,
        }
      : null;
  const options: { id: Delivery; title: string; tag: string; note: string; icon: React.ReactNode; disabled: boolean; meter: Meter | null }[] = [
    {
      id: "browser",
      title: "In my browser",
      tag: "Default",
      note: "Talk to it right here with your microphone. Nothing to set up.",
      icon: <Monitor className="size-5" strokeWidth={1.8} />,
      disabled: false,
      meter: browserMeter,
    },
    {
      id: "phone",
      title: "On my phone",
      tag: "Telephony",
      note: phoneNote,
      icon: <Smartphone className="size-5" strokeWidth={1.8} />,
      disabled: !phoneAvailable,
      meter: phoneMeter,
    },
  ];
  const nextLabel = browserLeft === 0 && delivery === "browser" && !workspace ? "See my options" : "Create my agent";
  return (
    <QuestionFrame
      index={4}
      template={template}
      title="How do you want to take the test call?"
      note="You can switch any time before the call."
      onBack={onBack}
      action={<NextButton disabled={false} onClick={onNext} label={nextLabel} />}
    >
      <div role="radiogroup" aria-label="Test call" className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        {options.map((o) => {
          const on = delivery === o.id && !o.disabled;
          return (
            <button
              key={o.id}
              type="button"
              role="radio"
              aria-checked={on}
              disabled={o.disabled}
              onClick={() => onChange(o.id)}
              className={`${choiceClass(on)} min-h-[132px] gap-2 disabled:cursor-not-allowed disabled:opacity-55 disabled:hover:border-v-line`}
            >
              <span className="flex w-full items-center justify-between gap-3">
                <span className={`flex size-10 items-center justify-center rounded-full ${on ? "bg-v-fg text-white" : "bg-v-pale text-v-fg"}`}>{o.icon}</span>
                <span className="rounded-v-sm bg-v-pale px-2 py-0.5 font-mono text-[10px] font-semibold uppercase tracking-[.12em] text-v-muted-2">
                  {o.tag}
                </span>
              </span>
              <span className="flex items-center gap-1.5 text-[18px] font-semibold leading-snug">
                {o.title}
                {on ? <Check className="size-4" strokeWidth={2.6} /> : null}
              </span>
              <span className="text-[13.5px] leading-snug text-v-muted-2">{o.note}</span>
              {o.meter ? (
                <span className="mt-auto flex w-full flex-col gap-1.5 border-t border-v-line pt-3">
                  <UsageMeter used={o.meter.used} limit={o.meter.limit} remaining />
                  <span className={`text-[12.5px] font-medium ${o.meter.warn ? "text-[#9a3412]" : "text-v-muted-2"}`}>{o.meter.label}</span>
                </span>
              ) : null}
            </button>
          );
        })}
      </div>
    </QuestionFrame>
  );
}

interface Meter {
  used: number;
  limit: number;
  label: string;
  /** Nothing left: the label reads as a warning. */
  warn: boolean;
}
