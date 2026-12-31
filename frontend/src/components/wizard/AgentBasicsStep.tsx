"use client";

import { NameStep } from "@/components/wizard/NameStep";
import { PromptKnowledgeStep } from "@/components/wizard/PromptKnowledgeStep";
import { UseCaseRow } from "@/components/wizard/UseCaseRow";
import type { LanguagesMap } from "@/lib/catalog-types";
import type { AgentForm } from "@/lib/wizard-data";

interface AgentBasicsStepProps {
  form: AgentForm;
  onChange: <K extends keyof AgentForm>(key: K, value: AgentForm[K]) => void;
  languages: LanguagesMap;
  onOpenLibrary: () => void;
  onNotify: (title: string, note: string) => void;
}

/** Name, greeting, and prompt & knowledge base converged into one step — they're
 * all "who this agent is and what it says", so splitting them across separate
 * pages was more clicking than the content warranted. Composes the two
 * existing step components rather than duplicating their fields. The use-case
 * row sits on top because it can write all of them. Shared by agent creation
 * and the agent edit page, so both get the row (pre-set from `form.useCase`). */
export function AgentBasicsStep({ form, onChange, languages, onOpenLibrary, onNotify }: AgentBasicsStepProps) {
  return (
    <div className="flex flex-col gap-8 animate-v-rise">
      {/* The scheme use-case row only for agents that already have one (made by
          the retired scheme-discovery flow); new agents start generic. */}
      {form.useCase ? <UseCaseRow form={form} onChange={onChange} onNotify={onNotify} /> : null}
      <NameStep form={form} onChange={onChange} languages={languages} onNotify={onNotify} />
      <div className="border-t border-v-line" />
      <PromptKnowledgeStep form={form} onChange={onChange} onOpenLibrary={onOpenLibrary} onNotify={onNotify} />
    </div>
  );
}
