"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { CheckCircle2, Clock, Phone, Settings, User } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { AgentBasicsStep } from "@/components/wizard/AgentBasicsStep";
import { LanguageProvidersStep } from "@/components/wizard/LanguageProvidersStep";
import { DeliveryStep } from "@/components/wizard/DeliveryStep";
import { CallDetailsStep } from "@/components/wizard/CallDetailsStep";
import { ReviewStep } from "@/components/wizard/ReviewStep";
import { PromptLibraryDialog } from "@/components/wizard/PromptLibraryDialog";
import { SectionNav, type SectionNavItem } from "@/components/wizard/SectionNav";
import { useToast } from "@/components/ui/useToast";
import { RequirePermission } from "@/components/PermissionsProvider";
import { AgentForm, DEFAULT_FORM } from "@/lib/wizard-data";
import type { AgentApiResponse } from "@/lib/api-types";
import { PromptModule } from "@/lib/prompt-modules";
import { useSyncCustomVariables } from "@/lib/use-sync-custom-variables";
import { activeLanguageStack, allLanguageStacksReady } from "@/lib/language-stacks";
import { useLanguageStackDefaults } from "@/lib/use-language-stack-defaults";
import { useWizardCatalogs } from "@/lib/use-wizard-catalogs";

const STEPS: SectionNavItem[] = [
  { id: "agent", title: "Agent", subtitle: "Name, greeting & prompt", icon: User },
  { id: "language", title: "Engine", subtitle: "STT · LLM · TTS", icon: Settings },
  { id: "delivery", title: "Delivery", subtitle: "Select provider", icon: Phone },
  { id: "call-details", title: "Call", subtitle: "Timeouts & silence", icon: Clock },
  { id: "review", title: "Review", subtitle: "Confirm", icon: CheckCircle2 },
];

const NEXT_LABEL: Record<string, string> = {
  agent: "Next — engine & providers",
  language: "Next — delivery",
  delivery: "Next — call details",
  "call-details": "Next — review",
};

/** Form steps stay narrow for a readable line length. */
function wizardContentWidthClass(): string {
  return "max-w-3xl";
}

export default function AgentCreationPage() {
  return (
    <RequirePermission permission="agents:write" what="create agents">
      <FlowChooser />
    </RequirePermission>
  );
}

/** Start from scratch: the full wizard, for any kind of agent (the
 * scheme-discovery quick flow is gone; the Package Builder is the guided way). */
function FlowChooser() {
  return <AgentCreation />;
}

function AgentCreation() {
  const router = useRouter();
  const [step, setStep] = useState(0);
  // Each step opens at its top, not at the previous step's scroll position.
  const scrollRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    scrollRef.current?.scrollTo({ top: 0 });
  }, [step]);
  // Furthest step ever reached — going back to re-check an earlier step
  // shouldn't re-lock the ones already filled in ahead of it.
  const [maxStep, setMaxStep] = useState(0);
  const [form, setForm] = useState<AgentForm>(DEFAULT_FORM);
  const [libraryOpen, setLibraryOpen] = useState(false);
  // The draft agent created as soon as Review is reached — lives here (not in
  // ReviewStep) so it survives navigating away from Review and back.
  const [draftAgent, setDraftAgent] = useState<AgentApiResponse | null>(null);

  const activeStack = activeLanguageStack(form);
  const catalogs = useWizardCatalogs(
    form.langs,
    activeStack.sttProvider,
    activeStack.ttsProvider,
    activeStack.llmProvider,
  );
  const { notify, toastNode } = useToast();

  const onChange = <K extends keyof AgentForm>(key: K, value: AgentForm[K]) =>
    setForm((f) => ({ ...f, [key]: value }));

  useEffect(() => {
    setMaxStep((m) => Math.max(m, step));
  }, [step]);

  useSyncCustomVariables(form, onChange);
  // Per-language STT/TTS/LLM stacks: pick providers, models and voice that
  // match each language's filtered catalog (replaces the old flat-field defaults).
  useLanguageStackDefaults(form, catalogs, setForm);

  const jumpTo = (id: string) => {
    const idx = STEPS.findIndex((s) => s.id === id);
    if (idx >= 0) setStep(idx);
  };

  const insertModule = (m: PromptModule) => {
    setForm((f) => ({
      ...f,
      prompt: f.prompt.includes(m.text) ? f.prompt : `${f.prompt}\n\n${m.text}`,
    }));
  };

  const languageProvidersReady = form.langs.length > 0 && allLanguageStacksReady(form);

  const currentId = STEPS[step]?.id ?? "agent";
  const showFooter = currentId !== "review";

  const canAdvance =
    (currentId !== "agent" || Boolean(form.name)) &&
    (currentId !== "language" || languageProvidersReady) &&
    !catalogs.loading;

  const advanceBlockedReason =
    currentId === "agent" && !form.name
      ? "Give it a name to continue"
      : currentId === "language" && !languageProvidersReady
        ? "Select a language and STT/TTS/LLM providers to continue"
        : undefined;

  return (
    <main className="flex h-[calc(100dvh-var(--shell-chrome))] w-full flex-col">
      <div className="shrink-0">
        <SectionNav
          items={STEPS.map((s, i) => ({ ...s, disabled: i > maxStep }))}
          activeId={currentId}
          onSelect={(id) => jumpTo(id)}
          eyebrow="Create an agent"
        />
      </div>

      {/* Scrolls internally so the footer below never has to move — it's
          always the last flex child of this fixed-height shell, at the same
          screen position on every step regardless of that step's content
          height. min-h-0 is required for a flex-1 child to actually shrink
          and scroll instead of growing past its container (the usual
          flexbox-overflow gotcha) — deliberately not overflow-hidden on
          <main> itself, since that would clip the top/bottom bars' bleed. */}
      <div ref={scrollRef} data-wizard-scroll className="scrollbar-hide flex min-h-0 flex-1 overflow-y-auto py-6">
        <div
          className={`mx-auto flex w-full flex-col gap-8 ${wizardContentWidthClass()}`}
        >
          {catalogs.error ? (
            <div className="rounded-v-md border border-v-danger-line bg-v-danger-pale px-4 py-3 text-sm text-v-danger">
              {catalogs.error}
            </div>
          ) : null}

          {catalogs.loading ? (
            <div className="text-sm text-v-muted">Loading provider catalogs…</div>
          ) : null}

          {currentId === "agent" && !catalogs.loading ? (
            <AgentBasicsStep
              form={form}
              onChange={onChange}
              languages={catalogs.languages}
              onOpenLibrary={() => setLibraryOpen(true)}
              onNotify={notify}
            />
          ) : null}

          {currentId === "language" && !catalogs.loading ? (
            <LanguageProvidersStep form={form} setForm={setForm} catalogs={catalogs} />
          ) : null}

          {currentId === "delivery" && !catalogs.loading ? (
            <DeliveryStep form={form} catalogs={catalogs} onChange={onChange} />
          ) : null}

          {currentId === "call-details" && !catalogs.loading ? (
            <CallDetailsStep form={form} onChange={onChange} languages={catalogs.languages} onNotify={notify} />
          ) : null}

          {currentId === "review" && !catalogs.loading ? (
            <ReviewStep
              form={form}
              catalogs={catalogs}
              onChange={onChange}
              agentId={draftAgent?.agent_id ?? null}
              savedCategory={draftAgent?.agent_category ?? null}
              onAgentSaved={setDraftAgent}
              onFinish={() => router.push("/dashboard")}
              onEditStep={jumpTo}
            />
          ) : null}
        </div>
      </div>

      {showFooter ? (
        <div className="-mx-(--shell-px) -mb-(--shell-pt) flex shrink-0 border-t border-v-line bg-white px-(--shell-px) py-3 sm:py-5">
          <div className="mx-auto flex w-full max-w-3xl flex-wrap items-center justify-between gap-x-4 gap-y-2">
            {advanceBlockedReason ? (
              <p className="m-0 w-full text-xs text-v-muted sm:hidden">{advanceBlockedReason}</p>
            ) : null}
            <Button variant="ghost" onClick={() => (step === 0 ? router.push("/new-agent") : setStep((s) => Math.max(0, s - 1)))}>
              Back
            </Button>
            <span className="flex flex-1 flex-wrap items-center justify-end gap-4">
              <span className="text-xs font-light text-v-muted">
                Step {step + 1} of {STEPS.length - 1}
                <span className="max-sm:hidden"> · you can change anything later</span>
              </span>
              <Button
                data-tour="wizard-next-button"
                disabled={!canAdvance}
                title={advanceBlockedReason}
                onClick={() => setStep((s) => Math.min(STEPS.length - 1, s + 1))}
              >
                {NEXT_LABEL[currentId] ?? "Next"}
              </Button>
            </span>
          </div>
        </div>
      ) : null}

      <PromptLibraryDialog
        open={libraryOpen}
        onClose={() => setLibraryOpen(false)}
        currentPrompt={form.prompt}
        onInsert={insertModule}
      />
      {toastNode}
    </main>
  );
}
