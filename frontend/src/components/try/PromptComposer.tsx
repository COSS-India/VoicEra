"use client";

import { useEffect, useRef, useState } from "react";
import { ArrowUp, ChevronDown, FileText, Globe, Languages, Link2, Loader2, Mic, PenLine, Plus, Square, X } from "lucide-react";
import { segmentsOf, WHEN_OPTIONS, type SlotKind, type SlotValues } from "@/lib/landing-prompts";
import { addLinkSource, uploadSource, type AddedSource, type TryLanguage } from "@/lib/api/try-agent";
import { useDictation } from "@/lib/use-dictation";

export type ComposerMode = "sentence" | "text";

/** Documents and links a visitor can attach before building (the same limit as Q2). */
export const MAX_ATTACHMENTS = 3;

type Tool = "attach" | "link" | null;

/** The prompt box. It starts empty, as one line with the arrow. Once there is
 * something in it (a ready-made prompt, typed or spoken text, an attachment)
 * a toolbar opens under the text: attach a document or link, the language the
 * agent speaks, the mic and the arrow.
 *
 * In ``sentence`` mode it shows a ready-made prompt with the language (and
 * timing) as highlighted words the visitor can change in place; the pencil,
 * or a click on the words, turns it into a normal text box. */
export function PromptComposer({
  mode,
  promptText,
  values,
  description,
  onDescription,
  languages,
  selectedLanguage,
  onLanguage,
  onWhen,
  openSlot,
  onOpenSlot,
  onEdit,
  onSubmit,
  canSend,
  routing,
  attachments,
  onAttachments,
  beam,
}: {
  mode: ComposerMode;
  /** The prompt with its {lang}/{when} slots (sentence mode). */
  promptText: string | null;
  values: SlotValues;
  description: string;
  onDescription: (text: string) => void;
  languages: TryLanguage[];
  /** The language the agent will speak, if fixed. */
  selectedLanguage: string | null;
  onLanguage: (code: string) => void;
  onWhen: (when: string) => void;
  openSlot: SlotKind | null;
  onOpenSlot: (slot: SlotKind | null) => void;
  onEdit: () => void;
  onSubmit: () => void;
  canSend: boolean;
  routing: boolean;
  /** The visitor's own documents and links, added to the agent's knowledge. */
  attachments: AddedSource[];
  onAttachments: (next: AddedSource[]) => void;
  /** The public page's style (a soft blue halo). */
  beam: boolean;
}) {
  const box = useRef<HTMLTextAreaElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const [tool, setTool] = useState<Tool>(null);
  const [link, setLink] = useState("");
  const [busy, setBusy] = useState<"" | "upload" | "link">("");
  const [attachError, setAttachError] = useState("");
  // What was in the box when the mic started; speech is added after it.
  const spokenBase = useRef("");
  const dictation = useDictation((heard) => onDescription(spokenBase.current ? `${spokenBase.current} ${heard}` : heard));

  // The box grows with what's typed, up to about seven lines. While empty it
  // stays one line: on a narrow screen the wrapped placeholder would otherwise
  // stretch the round, single-line pill into a tall oval.
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    el.style.height = "auto";
    if (description) el.style.height = `${Math.min(el.scrollHeight, 188)}px`;
  }, [description, mode]);

  // Escape closes whichever tray is open.
  useEffect(() => {
    if (!openSlot && !tool) return;
    const close = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      onOpenSlot(null);
      setTool(null);
    };
    window.addEventListener("keydown", close);
    return () => window.removeEventListener("keydown", close);
  }, [openSlot, tool, onOpenSlot]);

  const sentence = mode === "sentence" && promptText ? segmentsOf(promptText, values) : null;
  const expanded = Boolean(sentence) || description.trim() !== "" || attachments.length > 0 || Boolean(openSlot) || tool !== null || dictation.listening;
  const full = attachments.length >= MAX_ATTACHMENTS;
  const language = languages.find((l) => l.code === selectedLanguage) ?? null;

  const openTray = (slot: SlotKind | null, next: Tool) => {
    onOpenSlot(slot);
    setTool(next);
    setAttachError("");
  };

  async function attach(kind: "upload" | "link", run: () => Promise<AddedSource>) {
    setBusy(kind);
    setAttachError("");
    try {
      const added = await run();
      onAttachments([...attachments.filter((a) => a.source_id !== added.source_id), added].slice(-MAX_ATTACHMENTS));
      setLink("");
      setTool(null);
    } catch (err) {
      setAttachError(err instanceof Error ? err.message : "Couldn't add that.");
    } finally {
      setBusy("");
    }
  }

  const toggleMic = () => {
    if (dictation.listening) {
      dictation.stop();
      return;
    }
    if (sentence) onEdit();
    spokenBase.current = description.trim();
    openTray(null, null);
    dictation.start(`${selectedLanguage ?? "en"}-IN`);
  };

  const options: { text: string; sub?: string; value: string; on: boolean }[] =
    openSlot === "lang"
      ? languages.map((l) => ({ text: l.name, sub: l.native !== l.name ? l.native : undefined, value: l.code, on: l.code === selectedLanguage }))
      : openSlot === "when"
        ? WHEN_OPTIONS.map((w) => ({ text: w, value: w, on: w === values.when }))
        : [];

  const sendButton = (
    <button
      type="submit"
      disabled={!canSend}
      aria-label={routing ? "Building your agent" : "Build my agent"}
      aria-busy={routing}
      className="flex size-10 shrink-0 items-center justify-center rounded-full bg-[linear-gradient(135deg,#3f6bee,#1740c4)] text-white shadow-[0_1px_2px_rgba(31,78,232,.4),0_8px_18px_-8px_rgba(31,78,232,.55)] transition-[filter,transform] hover:brightness-110 active:scale-95 disabled:bg-none disabled:bg-[#c8d2f5] disabled:shadow-none"
    >
      {routing ? (
        <span aria-hidden="true" className="v-wave flex h-[16px] items-center gap-[3px]">
          <i className="h-full" />
          <i className="h-full" />
          <i className="h-full" />
          <i className="h-full" />
        </span>
      ) : (
        <ArrowUp className="size-[18px]" strokeWidth={2.4} />
      )}
    </button>
  );

  const toolButton = (on: boolean) =>
    `inline-flex h-9 shrink-0 items-center gap-1.5 rounded-full border text-[13.5px] font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-45 ${
      on ? "border-v-accent/40 bg-v-pale text-v-accent-deep" : "border-v-line bg-white text-v-muted-2 hover:border-v-line-strong hover:text-v-fg"
    }`;

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        if (canSend) onSubmit();
      }}
      className={`overflow-hidden bg-white transition-[box-shadow,border-color] focus-within:shadow-[0_0_0_4px_rgba(31,78,232,.08),0_18px_40px_-24px_rgba(31,78,232,.45)] ${
        expanded ? "rounded-[28px]" : "rounded-full"
      } ${
        beam
          ? "border border-v-accent/20 shadow-[0_1px_2px_rgba(16,24,40,.05),0_18px_40px_-24px_rgba(31,78,232,.45)] focus-within:border-v-accent/45"
          : "border border-v-line-strong focus-within:border-v-accent"
      }`}
    >
      {attachments.length ? (
        <ul aria-label="Your documents and links" className="m-0 flex list-none flex-wrap gap-2 px-4 pt-3.5 sm:px-5">
          {attachments.map((a) => (
            <li
              key={a.source_id}
              className="v-tray-in inline-flex max-w-full items-center gap-2 rounded-[12px] border border-v-line bg-v-surface-sunk py-1.5 pl-2 pr-1.5"
            >
              <span className="flex size-7 shrink-0 items-center justify-center rounded-[8px] bg-white text-v-accent">
                {a.kind === "link" ? <Globe className="size-3.5" strokeWidth={2} /> : <FileText className="size-3.5" strokeWidth={2} />}
              </span>
              <span className="flex min-w-0 flex-col leading-tight">
                <span className="max-w-[200px] truncate text-[13px] font-medium text-v-fg">{a.name}</span>
                <span className="text-[11.5px] text-v-muted">
                  {a.card_count} {a.card_count === 1 ? "section" : "sections"} read
                </span>
              </span>
              <button
                type="button"
                aria-label={`Remove ${a.name}`}
                onClick={() => onAttachments(attachments.filter((x) => x.source_id !== a.source_id))}
                className="flex size-6 shrink-0 items-center justify-center rounded-full text-v-muted hover:bg-v-soft hover:text-v-fg"
              >
                <X className="size-3.5" strokeWidth={2.2} />
              </button>
            </li>
          ))}
        </ul>
      ) : null}

      <div className={`flex items-end gap-3 ${expanded ? "pb-1 pl-5 pr-2.5 pt-3 sm:pl-6 sm:pt-3.5" : "py-2 pl-6 pr-2 sm:pl-7"}`}>
        {sentence ? (
          <div className="min-w-0 flex-1 py-1 pr-2">
            <p className="m-0 text-[15px] leading-[1.7] tracking-[-.005em] text-v-fg sm:text-[16px]">
              {sentence.map((s, i) =>
                s.kind === "slot" ? (
                  <button
                    key={`${s.slot}-${i}`}
                    type="button"
                    aria-haspopup="true"
                    aria-expanded={openSlot === s.slot}
                    aria-label={s.slot === "lang" ? `Language: ${s.value}. Change it` : `When: ${s.value}. Change it`}
                    onClick={() => openTray(openSlot === s.slot ? null : s.slot, null)}
                    className={`ml-0.5 inline-flex items-baseline gap-1 rounded-t-[8px] rounded-b-[3px] border-b-2 border-dashed border-v-accent bg-v-pale px-1.5 font-semibold text-v-accent transition-colors hover:bg-v-blue-soft ${
                      openSlot === s.slot ? "outline-2 outline-offset-2 outline-v-accent" : ""
                    }`}
                  >
                    {s.value}
                    <ChevronDown className="size-3.5 self-center" strokeWidth={2.4} aria-hidden="true" />
                  </button>
                ) : (
                  <span key={`t-${i}`} onClick={onEdit} className="cursor-text">
                    {s.text}
                  </span>
                ),
              )}
            </p>
          </div>
        ) : (
          <>
            <label htmlFor="describe" className="sr-only">
              Describe what the agent should do
            </label>
            <textarea
              id="describe"
              ref={box}
              rows={1}
              maxLength={600}
              autoFocus={mode === "text" && Boolean(description)}
              value={description}
              onChange={(e) => onDescription(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  if (canSend) onSubmit();
                }
              }}
              placeholder={dictation.listening ? "Listening…" : "Describe what your agent should do"}
              className="max-h-[188px] min-h-[40px] flex-1 resize-none self-center bg-transparent py-2 text-[15px] leading-7 text-v-fg outline-none placeholder:truncate placeholder:text-v-faint sm:text-[16px]"
            />
          </>
        )}
        {expanded ? null : sendButton}
      </div>

      {expanded ? (
        <div className="v-tray-in flex items-center gap-1.5 px-3 pb-3 pt-1 sm:px-4">
          <button
            type="button"
            aria-label="Add a document or link"
            aria-expanded={tool === "attach" || tool === "link"}
            disabled={full}
            title={full ? `Up to ${MAX_ATTACHMENTS} documents or links` : "Add a document or link"}
            onClick={() => openTray(null, tool ? null : "attach")}
            className={`${toolButton(tool !== null)} w-9 justify-center`}
          >
            {busy ? <Loader2 className="size-4 animate-spin" strokeWidth={2.2} /> : <Plus className="size-[18px]" strokeWidth={2} />}
          </button>
          <button
            type="button"
            aria-haspopup="true"
            aria-expanded={openSlot === "lang"}
            onClick={() => openTray(openSlot === "lang" ? null : "lang", null)}
            className={`${toolButton(openSlot === "lang" || Boolean(language))} min-w-0 px-3`}
          >
            <Languages className="size-4 shrink-0" strokeWidth={2} aria-hidden="true" />
            <span className="truncate">{language ? language.name : "Language"}</span>
            <ChevronDown className="size-3.5 shrink-0" strokeWidth={2.2} aria-hidden="true" />
          </button>
          {sentence ? (
            <button type="button" aria-label="Edit the text" title="Edit the text" onClick={onEdit} className={`${toolButton(false)} w-9 justify-center`}>
              <PenLine className="size-4" strokeWidth={2} />
            </button>
          ) : null}
          <span className="flex-1" />
          {dictation.supported ? (
            <button
              type="button"
              aria-label={dictation.listening ? "Stop listening" : "Speak your prompt"}
              aria-pressed={dictation.listening}
              onClick={toggleMic}
              className={`relative flex size-10 shrink-0 items-center justify-center rounded-full transition-colors ${
                dictation.listening ? "bg-v-pale text-v-accent" : "text-v-muted-2 hover:bg-v-soft hover:text-v-fg"
              }`}
            >
              {dictation.listening ? (
                <>
                  <span aria-hidden="true" className="absolute inset-0 rounded-full border-2 border-v-accent/40 motion-safe:animate-ping" />
                  <Square className="size-3.5 fill-current" strokeWidth={0} />
                </>
              ) : (
                <Mic className="size-[19px]" strokeWidth={2} />
              )}
            </button>
          ) : null}
          {sendButton}
        </div>
      ) : null}

      {dictation.error ? (
        <p role="status" className="m-0 border-t border-v-line px-5 py-2.5 text-[13px] text-v-muted-2 sm:px-6">
          {dictation.error}
        </p>
      ) : null}

      {options.length ? (
        <div
          role="group"
          aria-label={openSlot === "lang" ? "Change the language" : "Change the timing"}
          className="v-tray-in flex flex-wrap items-center gap-2 border-t border-v-line bg-v-surface-sunk px-5 py-3 sm:px-6"
        >
          <span className="mr-1 text-[13px] font-semibold text-v-muted-2">{openSlot === "lang" ? "Speaks" : "Change to"}</span>
          {options.map((o) => (
            <button
              key={o.value}
              type="button"
              aria-pressed={o.on}
              onClick={() => {
                if (openSlot === "lang") onLanguage(o.value);
                else onWhen(o.value);
                onOpenSlot(null);
              }}
              className={`inline-flex items-baseline gap-1.5 rounded-full border px-3.5 py-1.5 text-[13.5px] transition-colors ${
                o.on ? "border-v-accent bg-v-accent font-semibold text-white" : "border-v-line bg-white text-v-fg hover:border-v-line-strong"
              }`}
            >
              {o.text}
              {o.sub ? (
                <span lang="mul" className={o.on ? "text-white/75" : "text-v-muted"}>
                  {o.sub}
                </span>
              ) : null}
            </button>
          ))}
        </div>
      ) : null}

      {tool === "attach" ? (
        <div className="v-tray-in grid grid-cols-1 gap-2 border-t border-v-line bg-v-surface-sunk px-4 py-3 sm:grid-cols-2 sm:px-5">
          <button
            type="button"
            disabled={busy !== ""}
            onClick={() => fileRef.current?.click()}
            className="flex items-center gap-3 rounded-[14px] border border-v-line bg-white px-3.5 py-3 text-left transition-colors hover:border-v-accent/40 disabled:opacity-50"
          >
            <span className="flex size-8 shrink-0 items-center justify-center rounded-[9px] bg-v-pale text-v-accent">
              {busy === "upload" ? <Loader2 className="size-4 animate-spin" strokeWidth={2.2} /> : <FileText className="size-4" strokeWidth={2} />}
            </span>
            <span className="flex flex-col leading-tight">
              <span className="text-[14px] font-semibold">{busy === "upload" ? "Reading it…" : "Upload a document"}</span>
              <span className="text-[12.5px] text-v-muted-2">PDF, Word or text file</span>
            </span>
          </button>
          <button
            type="button"
            disabled={busy !== ""}
            onClick={() => setTool("link")}
            className="flex items-center gap-3 rounded-[14px] border border-v-line bg-white px-3.5 py-3 text-left transition-colors hover:border-v-accent/40 disabled:opacity-50"
          >
            <span className="flex size-8 shrink-0 items-center justify-center rounded-[9px] bg-v-pale text-v-accent">
              <Link2 className="size-4" strokeWidth={2} />
            </span>
            <span className="flex flex-col leading-tight">
              <span className="text-[14px] font-semibold">Add a website link</span>
              <span className="text-[12.5px] text-v-muted-2">A public department or scheme page</span>
            </span>
          </button>
          {attachError ? <p className="m-0 text-[13px] text-v-danger sm:col-span-2">{attachError}</p> : null}
        </div>
      ) : null}

      {tool === "link" ? (
        <div className="v-tray-in flex flex-col gap-2 border-t border-v-line bg-v-surface-sunk px-4 py-3 sm:px-5">
          <div className="flex gap-2">
            <label htmlFor="attach-link" className="sr-only">
              Website link
            </label>
            <input
              id="attach-link"
              type="url"
              autoFocus
              value={link}
              onChange={(e) => setLink(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  if (link.trim() && !busy) void attach("link", () => addLinkSource(link.trim()));
                }
              }}
              placeholder="https://… a public page"
              className="h-10 min-w-0 flex-1 rounded-full border border-v-line bg-white px-4 text-[14px] outline-none focus:border-v-accent"
            />
            <button
              type="button"
              disabled={!link.trim() || busy !== ""}
              onClick={() => void attach("link", () => addLinkSource(link.trim()))}
              className="inline-flex h-10 shrink-0 items-center gap-1.5 rounded-full bg-v-fg px-4 text-[13.5px] font-semibold text-white disabled:opacity-40"
            >
              {busy === "link" ? <Loader2 className="size-4 animate-spin" strokeWidth={2.2} /> : null}
              {busy === "link" ? "Reading" : "Add"}
            </button>
          </div>
          {attachError ? <p className="m-0 text-[13px] text-v-danger">{attachError}</p> : null}
        </div>
      ) : null}

      <input
        ref={fileRef}
        type="file"
        accept=".pdf,.docx,.txt,application/pdf,text/plain"
        className="hidden"
        onChange={(e) => {
          const file = e.target.files?.[0];
          e.target.value = "";
          if (file) void attach("upload", () => uploadSource(file));
        }}
      />
    </form>
  );
}
