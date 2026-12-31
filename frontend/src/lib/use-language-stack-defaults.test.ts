import { useState } from "react";
import { renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { ProviderSettingsCatalog } from "@/lib/catalog-types";
import { EMPTY_LANGUAGE_STACK, type LanguageStack } from "@/lib/language-stacks";
import { useLanguageStackDefaults } from "@/lib/use-language-stack-defaults";
import type { WizardCatalogs } from "@/lib/use-wizard-catalogs";
import { DEFAULT_FORM } from "@/lib/wizard-data";

const settings = (provider: string, models: string[], voices: string[] = []) =>
  ({
    provider,
    name: provider,
    fields: { model: { examples: models, default: models[0] }, voice: { examples: voices } },
  }) as unknown as ProviderSettingsCatalog;
const providers = (...ids: string[]) =>
  Object.fromEntries(ids.map((id) => [id, { provider: id, name: id, authenticated: true }]));

const OLD = {
  sttSettings: settings("old-stt", ["old-stt-1"]),
  llmSettings: settings("old-llm", ["old-llm-1"]),
  ttsSettings: settings("old-tts", ["old-tts-1"], ["Ahana"]),
};
const NEW = {
  sttSettings: settings("new-stt", ["new-stt-1", "new-stt-2"]),
  llmSettings: settings("new-llm", ["new-llm-1", "new-llm-2"]),
  ttsSettings: settings("new-tts", ["new-tts-1", "new-tts-2"]), // the voice is typed in: no list
};
const NEW_PROVIDERS = { sttProvider: "new-stt", llmProvider: "new-llm", ttsProvider: "new-tts" };

/** The stack after the hook ran with the previous provider's settings, then with the new one's. */
function settle(stack: Partial<LanguageStack>) {
  const catalogs = (loaded: typeof OLD) =>
    ({
      loading: false,
      sttProviders: providers("old-stt", "new-stt"),
      llmProviders: providers("old-llm", "new-llm"),
      ttsProviders: providers("old-tts", "new-tts"),
      ...loaded,
    }) as unknown as WizardCatalogs;
  const { result, rerender } = renderHook(
    ({ loaded }) => {
      const [form, setForm] = useState({
        ...DEFAULT_FORM,
        langs: ["ta"],
        primaryLang: "ta",
        activeLang: "ta",
        languageStacks: { ta: { ...EMPTY_LANGUAGE_STACK, ...NEW_PROVIDERS, ...stack } },
      });
      useLanguageStackDefaults(form, catalogs(loaded), setForm);
      return form.languageStacks.ta!;
    },
    { initialProps: { loaded: OLD } },
  );
  rerender({ loaded: NEW });
  return result.current;
}

describe("useLanguageStackDefaults", () => {
  it("doesn't fill a new provider's voice from the previous provider's list", () => {
    expect(settle({})).toMatchObject({ sttModel: "new-stt-1", llmModel: "new-llm-1", ttsModel: "new-tts-1", voice: "" });
  });

  it("keeps a language's saved models and voice while its provider's settings load", () => {
    const saved = { sttModel: "new-stt-2", llmModel: "new-llm-2", ttsModel: "new-tts-2", voice: "saved-voice-id" };
    expect(settle(saved)).toMatchObject(saved);
  });
});
