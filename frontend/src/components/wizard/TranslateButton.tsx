"use client";

import { useEffect, useRef, useState } from "react";
import { Languages, Undo2 } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Spinner } from "@/components/ui/Spinner";
import { Tooltip } from "@/components/ui/Tooltip";
import { translateMessages } from "@/lib/api/copilot";
import type { LanguagesMap } from "@/lib/catalog-types";
import { languageLabel } from "@/lib/use-wizard-catalogs";

interface TranslateButtonProps {
  /** The messages on screen: the greeting, or every hold phrase. */
  texts: string[];
  primaryLang: string;
  languages: LanguagesMap;
  onChange: (texts: string[]) => void;
  onNotify: (title: string, note: string) => void;
}

/** Every translation made since the page was loaded, so the same text is never
 * sent to the AI twice. A translation is also its own entry: translating it
 * again changes nothing. */
const translations = new Map<string, string>();
const translationKey = (lang: string, text: string) => JSON.stringify([lang, text.trim()]);

/** Requests still running, so leaving the step and coming back doesn't repeat one. */
const requests = new Map<string, Promise<void>>();

function fetchTranslations(lang: string, texts: string[]): Promise<void> {
  const id = JSON.stringify([lang, texts]);
  const running = requests.get(id);
  if (running) return running;
  const request = translateMessages(texts, lang)
    .then(({ translated }) => {
      texts.forEach((text, i) => {
        translations.set(translationKey(lang, text), translated[i]);
        translations.set(translationKey(lang, translated[i]), translated[i]);
      });
    })
    .finally(() => requests.delete(id));
  requests.set(id, request);
  return request;
}

/** What the API takes in one request. */
const MAX_TEXTS = 20;
const MAX_CHARS = 1000;

/** Translates messages into the agent's primary language, whose voice speaks
 * them. The result stays editable and can be undone. */
export function TranslateButton({ texts, primaryLang, languages, onChange, onNotify }: TranslateButtonProps) {
  const [translating, setTranslating] = useState(false);
  // The messages before each translation, latest last.
  const [undoStack, setUndoStack] = useState<string[][]>([]);
  const before = undoStack[undoStack.length - 1];
  // Undoing after a phrase was added or removed would lose that.
  if (before && before.length !== texts.length) setUndoStack([]);

  // What is on screen, or null once this step closes. A translation of anything
  // else is dropped, so it never replaces newer text.
  const onScreen = JSON.stringify([primaryLang, texts]);
  const current = useRef<string | null>(null);
  useEffect(() => {
    current.current = onScreen;
    return () => {
      current.current = null;
    };
  }, [onScreen]);

  const language = languageLabel(languages, primaryLang);
  const saved = (text: string) => translations.get(translationKey(primaryLang, text));

  async function translate() {
    const missing = [...new Set(texts.map((text) => text.trim()))].filter((text) => text && saved(text) === undefined);
    if (missing.length > MAX_TEXTS || missing.some((text) => text.length > MAX_CHARS)) {
      onNotify(
        "Translation limit exceeded",
        `You can translate up to ${MAX_TEXTS} messages at a time, with up to ${MAX_CHARS.toLocaleString()} characters each.`,
      );
      return;
    }
    setTranslating(true);
    try {
      if (missing.length > 0) await fetchTranslations(primaryLang, missing);
      if (current.current !== onScreen) {
        onNotify("Translation not applied", "The text or step changed before the translation was ready.");
        return;
      }
      const next = texts.map((text) => saved(text) ?? text);
      if (next.every((text, i) => text === texts[i])) {
        onNotify("No translation needed", `The text is already in ${language}.`);
        return;
      }
      onChange(next);
      setUndoStack((stack) => [...stack, texts]);
    } catch (err) {
      onNotify("Couldn't translate the text", err instanceof Error ? err.message : "Something went wrong.");
    } finally {
      setTranslating(false);
    }
  }

  function undo() {
    onChange(before);
    setUndoStack((stack) => stack.slice(0, -1));
  }

  // "multi" detects the caller's language, so there is none to translate into.
  if (!primaryLang || primaryLang === "multi") return null;
  return (
    <span className="ml-auto flex items-center gap-2">
      {before && !translating ? (
        <Button type="button" size="sm" variant="ghost" onClick={undo}>
          <Undo2 className="size-3.5" strokeWidth={1.75} />
          Undo
        </Button>
      ) : null}
      {/* Above, so it never covers the translation. */}
      <Tooltip side="top" delayed text={`Translates to ${language}, the agent's primary language.`}>
        <Button
          type="button"
          size="sm"
          variant="pill-link"
          disabled={translating || !texts.some((text) => text.trim())}
          onClick={() => void translate()}
        >
          {translating ? <Spinner light={false} /> : <Languages className="size-3.5" strokeWidth={1.75} />}
          {translating ? "Translating…" : "Translate"}
        </Button>
      </Tooltip>
    </span>
  );
}
