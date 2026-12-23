"use client";

import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowRight, Monitor, PhoneCall, RotateCcw } from "lucide-react";
import { CallSummary } from "@/components/try/CallSummary";
import { Creating, type CreatedAgent } from "@/components/try/Creating";
import { Landing, type BuildPins } from "@/components/try/Landing";
import { LiveCall, type EndedCall } from "@/components/try/LiveCall";
import { PackageBuilderFrame, SaveToAgents } from "@/components/try/PackageBuilderFrame";
import { PhoneLive, PhoneStart, type PhoneOutcome } from "@/components/try/PhoneCall";
import { Orchestration, type OrchestrationResult } from "@/components/try/Orchestration";
import { PromptTrail } from "@/components/try/PromptTrail";
import { Ready } from "@/components/try/Ready";
import { SandboxFeatures, firstAgentBuilt } from "@/components/try/SandboxFeatures";
import {
  DeliveryQuestion,
  KnowledgeQuestion,
  LanguageQuestion,
  SectorQuestion,
  keptCards,
  newSetup,
  toAnswers,
  type Delivery,
  type Setup,
} from "@/components/try/SetupQuestions";
import { SignUpMenu } from "@/components/try/SignUpMenu";
import { TrialChip } from "@/components/try/TrialChip";
import { BrowserTriesUsed, PhoneNotAnswered, endReason } from "@/components/try/TryLimits";
import { TrialEnded, type TrialEndedKind } from "@/components/try/TrialEnded";
import { TryHeader, type TryStep } from "@/components/try/TryHeader";
import { BrandPreloader } from "@/components/ui/BrandPreloader";
import { ApiError } from "@/lib/api/http";
import {
  canCall,
  freePhoneCallUsed,
  getDemoSources,
  getTryAllowance,
  getTryCatalogue,
  markFreePhoneCallUsed,
  prepareTryCall,
  registerTryCall,
  routeDescription,
  saveTriedAgent,
  startPhoneCall,
  translateLines,
  type AddedSource,
  type DemoSources,
  type PhoneCallStarted,
  type TryAllowance,
  type TryCatalogue,
} from "@/lib/api/try-agent";
import { getSession } from "@/lib/auth-storage";
import { maskPersonal } from "@/lib/mask";

const noSubscribe = () => () => {};

export type Stage =
  | "landing"
  | "orchestrating"
  | "q1"
  | "q2"
  | "q3"
  | "q4"
  | "creating"
  | "ready"
  | "call"
  | "phone"
  | "phone-failed"
  | "summary"
  | "limit";

const STEP: Partial<Record<Stage, TryStep>> = { orchestrating: 1, q1: 1, q2: 1, q3: 1, q4: 1, creating: 1, ready: 2, "phone-failed": 2, summary: 3 };
const QUESTION_INDEX: Partial<Record<Stage, number>> = { q1: 1, q2: 2, q3: 3, q4: 4 };

// Names of the agents this browser built before signing up (display only: the
// server keeps the agents themselves and moves them in on sign-up).
const BUILT_KEY = "voicera.builtAgents";

function readBuilt(): string[] {
  try {
    const raw = JSON.parse(localStorage.getItem(BUILT_KEY) ?? "[]");
    return Array.isArray(raw) ? raw.filter((x): x is string => typeof x === "string").slice(-20) : [];
  } catch {
    return [];
  }
}

function rememberBuilt(name: string): string[] {
  const next = [...readBuilt(), name].slice(-20);
  try {
    localStorage.setItem(BUILT_KEY, JSON.stringify(next));
  } catch {
    /* ignore */
  }
  return next;
}

/** The agent builder: describe the agent (the router picks the template and
 * asks only what's missing) or pick one of six templates → up to four
 * questions (department, knowledge, language, browser or phone) → the agent is
 * assembled from the knowledge base → test call → transcript and Try again.
 *
 * ``public`` is the no-login landing page. A visitor gets free browser tries
 * (new ones a day after the last is used) and one free phone call, ever; the
 * way on after that is signing up, and every agent they built comes with them.
 * ``workspace`` is the Package Builder inside the sandbox: no allowances,
 * phone calls come from the sandbox's number, and agents save to Agents. */
/** The services kept from before (same sector), else the one the prompt matched. */
function guideServices(kept: string[], src: DemoSources): string[] {
  const offered = (src.services ?? []).map((x) => x.card_id);
  const still = kept.filter((id) => offered.includes(id));
  if (still.length) return still;
  const first = src.service_match ?? offered[0];
  return first ? [first] : [];
}

export function TryFlow({ mode = "public" }: { mode?: "public" | "workspace" }) {
  const workspace = mode === "workspace";
  const router = useRouter();
  const [stage, setStage] = useState<Stage>("landing");
  const [catalogue, setCatalogue] = useState<TryCatalogue | null>(null);
  const [loadError, setLoadError] = useState("");
  const [description, setDescription] = useState("");
  // Documents and links attached in the prompt box; they become Q2's own knowledge.
  const [attachments, setAttachments] = useState<AddedSource[]>([]);
  // A capsule's agent is created as soon as its department's knowledge is in.
  const createWhenReady = useRef(false);
  const [prompt, setPrompt] = useState<string | null>(null);
  const [routing, setRouting] = useState(false);
  // The prompt's set-up, shown step by step before the questions.
  const [orchestrated, setOrchestrated] = useState<OrchestrationResult | null>(null);
  const [afterOrchestration, setAfterOrchestration] = useState<Stage>("q1");
  const [routeNotice, setRouteNotice] = useState("");
  const [setup, setSetup] = useState<Setup | null>(null);
  const [sources, setSources] = useState<DemoSources | null>(null);
  const [created, setCreated] = useState<CreatedAgent | null>(null);
  const [greeting, setGreeting] = useState("");
  const [opening, setOpening] = useState("");
  const [english, setEnglish] = useState<string | null>(null);
  const [stale, setStale] = useState(false);
  const [starting, setStarting] = useState(false);
  const [startError, setStartError] = useState("");
  const [ended, setEnded] = useState<EndedCall | null>(null);
  const [endedOnPhone, setEndedOnPhone] = useState(false);
  const [triedOnce, setTriedOnce] = useState(false);
  const [delivery, setDelivery] = useState<Delivery>("browser");
  const [phoneCall, setPhoneCall] = useState<PhoneCallStarted | null>(null);
  const [phoneOutcome, setPhoneOutcome] = useState<PhoneOutcome | null>(null);
  const [lastPhone, setLastPhone] = useState("");
  const [phoneBlocked, setPhoneBlocked] = useState(false);
  const [freeUsedNow, setFreeUsedNow] = useState(false);
  const [features, setFeatures] = useState(false);
  // "Try again" with the free tries used up: the sign-up overlay.
  const [trialEnded, setTrialEnded] = useState<TrialEndedKind | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState("");
  const [allowance, setAllowance] = useState<TryAllowance | null>(null);
  const [limitResetsAt, setLimitResetsAt] = useState<string | null>(null);
  const [built, setBuilt] = useState<string[]>([]);
  // How the current agent was built: a phone agent didn't use a browser test.
  const [builtFor, setBuiltFor] = useState<Delivery>("browser");

  // Read after hydration (the server never has a session, nor the query string).
  const signedIn = useSyncExternalStore(noSubscribe, () => Boolean(getSession()), () => false);
  const review = useSyncExternalStore(noSubscribe, () => new URLSearchParams(window.location.search).get("review") === "1", () => false);
  const freeUsedBefore = useSyncExternalStore(noSubscribe, freePhoneCallUsed, () => false);
  const counted = !workspace && !signedIn;
  // Signed out only: this visitor's free phone call is used (the server enforces it).
  const freeUsed = counted && (freeUsedNow || (allowance ? allowance.phone.left <= 0 : freeUsedBefore));

  const refreshAllowance = useCallback(() => {
    if (!counted) return;
    getTryAllowance()
      .then(setAllowance)
      .catch(() => {});
  }, [counted]);

  useEffect(() => {
    getTryCatalogue()
      .then(setCatalogue)
      .catch((err) => setLoadError(err instanceof Error ? err.message : "Couldn't load the page."));
  }, []);

  useEffect(() => {
    refreshAllowance();
  }, [refreshAllowance]);

  useEffect(() => {
    // Browser-only storage, read once after hydration.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setBuilt(readBuilt());
  }, []);

  useEffect(() => {
    window.scrollTo({ top: 0 });
  }, [stage]);

  const template = catalogue?.templates.find((t) => t.template_id === setup?.templateId) ?? null;
  const sector = catalogue?.sectors.find((s) => s.sector_id === setup?.sectorId) ?? null;
  const languageName = [setup?.language, ...(setup?.extraLanguages ?? [])]
    .map((code) => catalogue?.languages.find((l) => l.code === code)?.name)
    .filter(Boolean)
    .join(", ");
  const answers = useMemo(() => (setup ? toAnswers(setup) : null), [setup]);
  const phoneAvailable = Boolean(workspace ? catalogue?.phone?.workspace_available : catalogue?.phone?.available);
  const callerId = (workspace ? catalogue?.phone?.workspace_caller_id : catalogue?.phone?.caller_id) ?? null;
  const onPhone = delivery === "phone" && phoneAvailable;
  // Signed out with today's browser tests used but the free phone call still
  // there: the agent is still built, for a phone call.
  const browserUsed = counted && allowance !== null && allowance.browser.left <= 0;
  const phoneInstead = browserUsed && phoneAvailable && !freeUsed;
  const switchToBrowser = useCallback(() => {
    setDelivery("browser");
    setPhoneBlocked(false);
    setStartError("");
  }, []);

  // A new sector means a new card list, so earlier unticks no longer apply.
  const patch = useCallback(
    (p: Partial<Setup>) =>
      setSetup((s) => (s ? { ...s, ...p, ...(p.sectorId && p.sectorId !== s.sectorId ? { excludedCards: [] } : {}) } : s)),
    [],
  );

  // The prompt's topic picks the matching sample case for an outbound demo
  // (a polio reminder for "remind parents about polio drops"). Read when the
  // sector is chosen, not on every edit of the topic field.
  const topicRef = useRef("");
  useEffect(() => {
    topicRef.current = setup?.topic ?? "";
  });

  // Q1/Q2 content for the chosen template and sector; prefill what the sheet has.
  const sourceKey = setup?.sectorId ? `${setup.templateId}|${setup.sectorId}` : "";
  useEffect(() => {
    if (!sourceKey) return;
    const [templateId, sectorId] = sourceKey.split("|");
    let cancelled = false;
    getDemoSources(templateId, sectorId, topicRef.current)
      .then((src) => {
        if (cancelled) return;
        setSources(src);
        setSetup((s) => {
          if (!s || s.templateId !== templateId || s.sectorId !== sectorId) return s;
          return {
            ...s,
            announcement: s.announcement || src.announcement || "",
            audience: s.audience || src.audience || "",
            reminder: s.reminder || src.reminder || "",
            excludedCards: src.cards.items ? s.excludedCards.filter((id) => src.cards.items?.some((c) => c.card_id === id)) : s.excludedCards,
            serviceCardIds: guideServices(s.serviceCardIds, src),
            surveyQuestions: null,
            complaintFlows: null,
          };
        });
        if (createWhenReady.current) {
          createWhenReady.current = false;
          setStage("creating");
        }
      })
      .catch(() => {
        if (cancelled) return;
        setSources(null);
        // No knowledge to build from: let the visitor see Q2 instead.
        if (createWhenReady.current) {
          createWhenReady.current = false;
          setStage("q2");
        }
      });
    return () => {
      cancelled = true;
      setSources(null);
    };
  }, [sourceKey]);

  function defaultLanguage(c: TryCatalogue, wanted: string | null): string | null {
    const ok = (code: string | null) => (code && canCall(c.languages.find((l) => l.code === code)) ? code : null);
    return ok(wanted) ?? ok(c.demo_language);
  }

  /** Back to the first screen, ready to build a new agent. */
  function startOver() {
    createWhenReady.current = false;
    setStage("landing");
    setSetup(null);
    setCreated(null);
    setEnded(null);
    setEndedOnPhone(false);
    setPhoneCall(null);
    setPhoneOutcome(null);
    setPrompt(null);
    setDescription("");
    setAttachments([]);
    setRouteNotice("");
    setStartError("");
    setTriedOnce(false);
    setStale(false);
    setTrialEnded(null);
    refreshAllowance();
  }

  /** A template card: its four questions in order, from the department on.
   * Nothing is guessed; a language picked in the box is pre-selected in Q3. */
  function startTemplate(templateId: string, language: string | null) {
    if (!catalogue) return;
    createWhenReady.current = false;
    setRouteNotice("");
    setPrompt(null);
    setOrchestrated(null);
    setSetup({ ...newSetup(templateId), language: language ? defaultLanguage(catalogue, language) : null, added: attachments });
    setStage("q1");
  }

  /** Send the box text to the router. What the visitor fixed by tapping (the
   * language, and the template and department of a capsule) is used as given;
   * the router fills in the rest. A capsule's agent is then built at once, with
   * no questions. A refusal from the router always stands. */
  async function routeAndStart(pins: BuildPins = { language: null, templateId: null }) {
    const text = description.trim();
    if (!catalogue || !text) return;
    createWhenReady.current = false;
    setRouting(true);
    setRouteNotice("");
    setPrompt(text);
    setOrchestrated(null);
    setSetup(null);
    // The chat opens at once: the set-up animates while the router works.
    setStage("orchestrating");
    try {
      const pinnedTemplate = pins.templateId && catalogue.templates.some((t) => t.template_id === pins.templateId) ? pins.templateId : null;
      const pinnedSector = pins.sectorId && catalogue.sectors.some((x) => x.sector_id === pins.sectorId) ? pins.sectorId : null;
      // A capsule whose template and department both exist here needs no router.
      const r = pins.direct && pinnedTemplate && pinnedSector ? null : await routeDescription(text);
      if (r && !r.template_id) {
        setPrompt(null);
        setStage("landing");
        setRouteNotice(r.reason || "That isn't something a public-service agent can do. Try describing it differently, or pick a template.");
        return;
      }
      const sectorId = pinnedSector ?? r?.sector_id ?? null;
      const templateId = pinnedTemplate ?? r?.template_id ?? catalogue.templates[0].template_id;
      // A capsule keeps the language shown in the box as it is; a typed
      // prompt's language must be one test calls work in.
      const pinnedLanguage = !pins.language
        ? null
        : pins.direct
          ? (catalogue.languages.find((l) => l.code === pins.language)?.code ?? null)
          : defaultLanguage(catalogue, pins.language);
      const language = pinnedLanguage ?? defaultLanguage(catalogue, r?.language ?? null);
      setSetup({
        ...newSetup(templateId),
        sectorId,
        topic: r?.topic ?? "",
        language,
        added: attachments,
        ...(pins.announcement ? { announcement: pins.announcement } : {}),
      });
      // A capsule builds straight away (browser test call, built-in knowledge).
      // Otherwise only what the prompt didn't answer is asked: the router's
      // ask_next decides which question opens; Q2 is always shown once there
      // is a sector, so the visitor sees what the agent will know.
      const direct = Boolean(pins.direct && sectorId && language);
      const next: Stage = direct ? "creating" : !sectorId ? "q1" : r?.ask_next === "q3" && !pinnedLanguage ? "q3" : "q2";
      if (direct) {
        setDelivery(phoneInstead ? "phone" : "browser");
        setPhoneBlocked(false);
        setEnded(null);
        setEndedOnPhone(false);
        setTriedOnce(false);
        setCreated(null);
      }
      setAfterOrchestration(next);
      setOrchestrated({
        template: catalogue.templates.find((t) => t.template_id === templateId)?.name ?? "A ready-made template",
        sector: catalogue.sectors.find((x) => x.sector_id === sectorId)?.name ?? null,
        language: language && (pinnedLanguage || language === r?.language) ? (catalogue.languages.find((l) => l.code === language)?.name ?? null) : null,
        remaining: direct ? 0 : 5 - (QUESTION_INDEX[next] ?? 1),
      });
    } catch (err) {
      setPrompt(null);
      setStage("landing");
      setRouteNotice(err instanceof Error ? err.message : "Couldn't read that just now. Pick a template instead.");
    } finally {
      setRouting(false);
    }
  }

  function onCreated(result: CreatedAgent) {
    setCreated(result);
    setBuiltFor(onPhone ? "phone" : "browser");
    setGreeting(result.agent.greeting);
    setOpening(result.prepared.opening || result.agent.opening);
    setEnglish(result.agent.opening_english);
    setStale(false);
    setPhoneBlocked(false);
    if (result.prepared.allowance) setAllowance(result.prepared.allowance);
    // Signed out only: the pop-up is a sign-up offer.
    if (counted) {
      setBuilt(rememberBuilt(result.agent.name));
      if (firstAgentBuilt()) setFeatures(true);
    }
    setStage("ready");
  }

  function onLimit(err: ApiError) {
    if (err.code === "browser_tries_used" && !onPhone && phoneAvailable && !freeUsed) {
      // Browser tests are used up, the free phone call isn't: build it for a
      // phone call instead (the build screen starts again with the new choice).
      refreshAllowance();
      setDelivery("phone");
      setPhoneBlocked(false);
      return;
    }
    if (err.code === "browser_tries_used") {
      setLimitResetsAt(typeof err.data?.resets_at === "string" ? err.data.resets_at : null);
      refreshAllowance();
      setStage("limit");
      setTrialEnded("browser");
    } else {
      // The free phone call is already used: the agent can still be tested in the browser.
      markFreePhoneCallUsed();
      setFreeUsedNow(true);
      setDelivery("browser");
      setStage("q4");
    }
  }

  /** The preview agent to call: a fresh one when the greeting changed since the last. */
  async function current(): Promise<CreatedAgent | null> {
    if (!created || !answers) return null;
    if (!stale) return created;
    const prepared = await prepareTryCall(answers, greeting, onPhone ? "phone" : "browser", signedIn, {
      agent_id: created.prepared.agent_id,
      preview_token: created.prepared.preview_token,
    });
    if (prepared.allowance) setAllowance(prepared.allowance);
    setOpening(prepared.opening);
    setStale(false);
    return { ...created, prepared };
  }

  async function startCall() {
    if (!created || !answers) return;
    setStarting(true);
    setStartError("");
    try {
      let next = (await current()) ?? created;
      // The first browser call uses the call id registered while the agent was made.
      if (stale || triedOnce) {
        next = { ...next, callId: (await registerTryCall(next.prepared.agent_id, next.prepared.preview_token, signedIn)).call_id };
      }
      setCreated(next);
      setTriedOnce(true);
      setStage("call");
    } catch (err) {
      setStartError(err instanceof Error ? err.message : "Couldn't start the call.");
    } finally {
      setStarting(false);
    }
  }

  async function startPhone(phone: string) {
    if (!created || !answers) return;
    setStarting(true);
    setStartError("");
    setLastPhone(phone);
    try {
      const next = (await current()) ?? created;
      const started = await startPhoneCall(next.prepared.agent_id, next.prepared.preview_token, phone, workspace);
      // The summary reads this call's record.
      setCreated({ ...next, callId: started.call_id });
      setPhoneCall(started);
      setPhoneOutcome(null);
      setTriedOnce(true);
      setStage("phone");
    } catch (err) {
      if (!workspace && err instanceof ApiError && (err.code === "phone_call_used" || (!err.code && err.status === 403))) {
        // The free phone call was already used (by this visitor, network or number).
        markFreePhoneCallUsed();
        setFreeUsedNow(true);
        setPhoneBlocked(true);
        setStage("ready");
        refreshAllowance();
      } else {
        setStartError(err instanceof Error ? err.message : "Couldn't place the call.");
      }
    } finally {
      setStarting(false);
    }
  }

  const onPhoneEnded = useCallback(
    (seconds: number, outcome: PhoneOutcome) => {
      setPhoneOutcome(outcome);
      if (outcome.allowance) setAllowance(outcome.allowance);
      if (!outcome.answered) {
        // Not answered: nothing was used. Workspace calls just go back to the number.
        setStage(workspace ? "ready" : "phone-failed");
        if (workspace) {
          setStartError(
            {
              busy: "The line was busy. Try again in a moment.",
              failed: "The call didn't go through. Check the number and try again.",
              no_answer: "The call wasn't answered. Try again when you're ready to pick up.",
            }[endReason(outcome.status)],
          );
        }
        return;
      }
      if (counted) {
        markFreePhoneCallUsed();
        setFreeUsedNow(true);
      }
      setEnded({
        seconds,
        transcript: outcome.transcript.map((t, i) => ({ key: `p${i}`, role: t.role, text: maskPersonal(t.text), english: null })),
      });
      setEndedOnPhone(true);
      setStage("summary");
    },
    [workspace, counted],
  );

  const callRef = useMemo(
    () => (created ? { agent_id: created.prepared.agent_id, preview_token: created.prepared.preview_token, call_id: created.callId } : null),
    [created],
  );

  function changeGreeting(text: string) {
    if (!created || !answers || text === greeting) return;
    const notice = created.agent.notice;
    setGreeting(text);
    // What will be spoken: the new greeting, with the notice before its last sentence (as the server adds it).
    const parts = text.split(/(?<=[.?!।])\s+/).filter(Boolean);
    setOpening(parts.length > 1 ? [...parts.slice(0, -1), notice, parts.at(-1)].join(" ") : `${text} ${notice}`);
    setEnglish(null);
    setStale(true);
    if (answers.language !== "en") {
      translateLines(answers.language, [text])
        .then(({ english: out }) => setEnglish(out[0] ? `${out[0]} (+ the AI and demo notice)` : null))
        .catch(() => {});
    }
  }

  async function saveToAgents() {
    if (!answers || !created || saving) return;
    setSaving(true);
    setSaveError("");
    try {
      const saved = await saveTriedAgent({ answers, greeting, label: created.agent.name, savedAt: Date.now() });
      router.push(`/dashboard?saved=${encodeURIComponent(saved.name)}`);
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : "Couldn't save the agent.");
      setSaving(false);
    }
  }

  // The summary's "Try again", by the rules for each kind of test.
  const browserLeft = allowance?.browser.left ?? null;
  let summaryActions: React.ReactNode = null;
  if (workspace) {
    summaryActions = (
      <div className="flex flex-wrap gap-3">
        <TryAgainButton label="Try again" onClick={startOver} />
        <button type="button" onClick={() => (onPhone ? setStage("ready") : void startCall())} className={QUIET_BUTTON}>
          {onPhone ? <PhoneCall className="size-4" strokeWidth={2} /> : <Monitor className="size-4" strokeWidth={2} />}
          Call this agent again
        </button>
      </div>
    );
  } else if (endedOnPhone) {
    summaryActions = (
      <div className="flex flex-wrap items-center gap-3">
        <TryAgainButton label="Try again" onClick={() => setTrialEnded("phone")} />
        {browserLeft !== 0 ? (
          <button type="button" onClick={startOver} className={QUIET_BUTTON}>
            <Monitor className="size-4" strokeWidth={2} />
            Build one to test in the browser
          </button>
        ) : null}
      </div>
    );
  } else if (browserLeft === 0 && phoneInstead) {
    summaryActions = (
      <div className="flex flex-wrap items-center gap-4">
        <TryAgainButton label="Try again" badge="by phone" onClick={startOver} />
        <span className="text-[13.5px] text-v-muted-2">Today&apos;s browser tests are used. Your free phone call is still there.</span>
      </div>
    );
  } else if (browserLeft === 0) {
    summaryActions = (
      <div className="flex flex-wrap items-center gap-4">
        <TryAgainButton label="Try again" badge="0 left" onClick={() => setTrialEnded("browser")} />
        <span className="text-[13.5px] text-v-muted-2">All {allowance?.browser.limit ?? 4} free browser tries are used for today.</span>
      </div>
    );
  } else {
    summaryActions = (
      <div className="flex flex-wrap items-center gap-4">
        <TryAgainButton label="Try again" badge={browserLeft !== null ? `${browserLeft} left` : undefined} onClick={startOver} />
        <span className="text-[13.5px] text-v-muted-2">Builds a new agent from the start.</span>
      </div>
    );
  }

  const agentLabel = [template?.name, sector?.name, languageName].filter(Boolean).join(" · ");
  const back = () => setStage(ended ? "summary" : "ready");
  const live = stage === "call" || stage === "phone";
  const rightOfHeader = signedIn ? (
    <Link
      href="/dashboard"
      className="inline-flex items-center rounded-v-md bg-v-fg px-4 py-2 text-[14px] font-semibold text-white transition-colors hover:bg-v-accent"
    >
      Open workspace
    </Link>
  ) : (
    <div className="flex items-center gap-2.5">
      {counted && allowance ? <TrialChip allowance={allowance} /> : null}
      <SignUpMenu showSignIn={stage === "landing"} />
    </div>
  );
  const header = live ? (
    <TryHeader right={<span className="text-v-muted-2">{agentLabel}</span>} />
  ) : (
    <TryHeader step={STEP[stage]} onLogo={startOver} right={stage === "creating" ? null : rightOfHeader} />
  );

  // A prompt-started agent shows the chat it came from above each question.
  const questionIndex = QUESTION_INDEX[stage];
  const trail =
    prompt && questionIndex && template ? (
      <PromptTrail
        prompt={prompt}
        understood={[template.name, sector?.name, setup?.language ? languageName : null].filter((x): x is string => Boolean(x))}
        remaining={5 - questionIndex}
      />
    ) : null;

  let body: React.ReactNode = null;
  if (!catalogue) {
    body = loadError ? (
      <div className="flex flex-1 flex-col items-center justify-center gap-3 px-4 py-16 text-center">
        <span className="text-[15px] text-v-danger">{loadError}</span>
        <button type="button" onClick={() => window.location.reload()} className="text-[14px] font-semibold text-v-accent hover:text-v-accent-deep">
          Try again
        </button>
      </div>
    ) : (
      <BrandPreloader fullScreen={!workspace} />
    );
  } else if (stage === "limit") {
    body = (
      <BrowserTriesUsed resetsAt={limitResetsAt ?? allowance?.browser.resets_at ?? null} limit={allowance?.browser.limit ?? 4} agentNames={built} />
    );
  } else if (stage === "orchestrating" && prompt) {
    body = (
      <Orchestration
        prompt={prompt}
        result={orchestrated}
        onDone={() => {
          if (afterOrchestration !== "creating" || sources) setStage(afterOrchestration);
          else createWhenReady.current = true;
        }}
      />
    );
  } else if (stage === "landing" || !setup || !template) {
    body = (
      <Landing
        templates={catalogue.templates}
        languages={catalogue.languages}
        defaultLanguage={catalogue.demo_language}
        description={description}
        onDescription={setDescription}
        onBuild={(pins) => void routeAndStart(pins)}
        onTemplate={startTemplate}
        routing={routing}
        notice={routeNotice}
        attachments={attachments}
        onAttachments={setAttachments}
        workspace={workspace}
      />
    );
  } else if (stage === "q1") {
    body = (
      <SectorQuestion
        template={template}
        sectors={catalogue.sectors}
        setup={setup}
        onSetup={patch}
        onBack={startOver}
        onNext={() => setStage("q2")}
        backLabel={workspace ? "Packages" : undefined}
      />
    );
  } else if (stage === "q2" && sector) {
    body = (
      <KnowledgeQuestion
        template={template}
        sector={sector}
        sources={sources}
        setup={setup}
        onSetup={patch}
        onBack={() => (prompt ? startOver() : setStage("q1"))}
        onNext={() => setStage("q3")}
      />
    );
  } else if (stage === "q3") {
    body = (
      <LanguageQuestion
        template={template}
        catalogue={catalogue}
        selected={setup.language ? [setup.language, ...setup.extraLanguages] : []}
        onChange={(codes) => patch({ language: codes[0] ?? null, extraLanguages: codes.slice(1) })}
        onBack={() => setStage(setup.sectorId ? "q2" : "q1")}
        onNext={() => {
          if (setup.sectorId && phoneInstead) setDelivery("phone");
          setStage(setup.sectorId ? "q4" : "q1");
        }}
      />
    );
  } else if (stage === "q4") {
    body = (
      <DeliveryQuestion
        template={template}
        delivery={onPhone ? "phone" : "browser"}
        onChange={(d) => {
          setDelivery(d);
          setPhoneBlocked(false);
        }}
        phoneAvailable={phoneAvailable}
        callerId={callerId}
        freeCallUsed={freeUsed}
        workspace={workspace}
        allowance={counted ? allowance : null}
        onBack={() => setStage("q3")}
        onNext={() => {
          const phone = delivery === "phone" && phoneAvailable;
          if (!phoneAvailable) setDelivery("browser");
          if (counted && !phone && allowance && allowance.browser.left <= 0) {
            setLimitResetsAt(allowance.browser.resets_at);
            setTrialEnded("browser");
            return;
          }
          setEnded(null);
          setEndedOnPhone(false);
          setTriedOnce(false);
          setCreated(null);
          setStage("creating");
        }}
      />
    );
  } else if (stage === "creating" && answers) {
    body = (
      <Creating
        answers={answers}
        languageName={languageName}
        expectedCards={sources ? keptCards(setup, sources) + setup.added.reduce((n, a) => n + a.card_count, 0) : null}
        delivery={onPhone ? "phone" : "browser"}
        signedIn={signedIn}
        onLimit={onLimit}
        onDone={onCreated}
        onBack={() => setStage("q4")}
      />
    );
  } else if (stage === "ready" && created && answers) {
    body = (
      <Ready
        templateName={created.agent.template.name}
        languageName={languageName}
        sectorName={created.agent.sector.name}
        cards={created.agent.cards}
        language={answers.language}
        opening={opening}
        english={english}
        greeting={greeting}
        notice={created.agent.notice}
        role={created.agent.role}
        onGreeting={changeGreeting}
        onChangeSources={() => setStage("q2")}
        onStart={() => void startCall()}
        starting={starting}
        error={startError}
        startNote={workspace ? "Uses your microphone. Save it to Agents whenever it sounds right." : undefined}
        callArea={
          onPhone ? (
            <PhoneStart
              callerId={callerId}
              workspace={workspace}
              starting={starting}
              blocked={counted && (phoneBlocked || freeUsed)}
              onCall={(phone) => void startPhone(phone)}
              onBrowser={browserUsed && builtFor === "phone" ? undefined : switchToBrowser}
            />
          ) : undefined
        }
        extra={workspace ? <SaveToAgents onSave={() => void saveToAgents()} saving={saving} error={saveError} /> : null}
        delivery={onPhone ? "phone" : "browser"}
        phoneOff={!phoneAvailable}
        browserOff={browserUsed && builtFor === "phone"}
        onDelivery={(d) => {
          if (d === "browser") switchToBrowser();
          else if (phoneAvailable) {
            setDelivery("phone");
            setStartError("");
          }
        }}
      />
    );
  } else if (stage === "call" && created && answers) {
    body = (
      <LiveCall
        key={created.callId}
        orgId={created.prepared.org_id}
        agentId={created.prepared.agent_id}
        callId={created.callId}
        previewToken={created.prepared.preview_token}
        // English under each line unless every language it speaks is English.
        language={[answers.language, ...(answers.extra_languages ?? [])].find((code) => code !== "en") ?? "en"}
        maxSeconds={created.prepared.max_call_seconds}
        role={created.agent.role}
        review={review}
        onEnded={(call) => {
          setEnded(call);
          setEndedOnPhone(false);
          setStage("summary");
        }}
        onFailed={back}
      />
    );
  } else if (stage === "phone" && created && phoneCall && callRef) {
    body = (
      <PhoneLive
        key={phoneCall.call_id}
        callRef={callRef}
        to={phoneCall.to}
        role={created.agent.role}
        maxSeconds={phoneCall.max_call_seconds}
        onEnded={onPhoneEnded}
      />
    );
  } else if (stage === "phone-failed" && created) {
    body = (
      <PhoneNotAnswered
        to={phoneCall?.to ?? "your phone"}
        status={phoneOutcome?.status ?? ""}
        retriesLeft={allowance ? allowance.phone.retries_left : null}
        calling={starting}
        error={startError}
        onCallAgain={() => (lastPhone ? void startPhone(lastPhone) : setStage("ready"))}
        onEditNumber={() => {
          setStartError("");
          setStage("ready");
        }}
        onNewAgent={startOver}
      />
    );
  } else if (stage === "summary" && ended && created && answers && callRef) {
    body = (
      <CallSummary
        key={created.callId}
        call={ended}
        callRef={callRef}
        language={answers.language}
        languageName={languageName}
        phone={endedOnPhone}
        actions={summaryActions}
        onSignIn={() => router.push("/signup")}
        keep={
          template
            ? {
                name: template.name,
                detail: [
                  [catalogue.languages.find((l) => l.code === answers.language)?.native, languageName].filter((x, i, all) => x && all.indexOf(x) === i).join(" "),
                  sector?.name,
                  `${created.agent.cards} ${created.agent.cards === 1 ? "document" : "documents"}`,
                ]
                  .filter(Boolean)
                  .join(" · "),
              }
            : undefined
        }
        launch={workspace ? <SaveToAgents panel onSave={() => void saveToAgents()} saving={saving} error={saveError} /> : undefined}
      />
    );
  }

  const withTrail = (
    <>
      {trail}
      {body}
    </>
  );

  if (workspace) {
    return (
      <PackageBuilderFrame
        stage={stage}
        templateName={template?.name ?? null}
        sectorName={sector?.name ?? null}
        cards={created ? created.agent.cards : sources && setup ? keptCards(setup, sources) : null}
        languageName={setup?.language ? languageName : null}
        delivery={stage === "landing" || !setup ? null : onPhone ? "phone" : "browser"}
        onRestart={startOver}
      >
        {withTrail}
      </PackageBuilderFrame>
    );
  }

  return (
    <div className="flex min-h-screen w-full flex-col bg-v-bg text-v-fg">
      {header}
      <main className="flex w-full flex-1 flex-col">{withTrail}</main>
      {features && created && stage === "ready" ? (
        <SandboxFeatures agentNames={[created.agent.name]} onClose={() => setFeatures(false)} />
      ) : null}
      {trialEnded ? (
        <TrialEnded
          kind={trialEnded}
          allowance={allowance}
          resetsAt={limitResetsAt ?? allowance?.browser.resets_at ?? null}
          agentNames={built}
          onBrowserTest={() => {
            setTrialEnded(null);
            startOver();
          }}
          onClose={() => setTrialEnded(null)}
        />
      ) : null}
    </div>
  );
}

const QUIET_BUTTON =
  "inline-flex items-center gap-2 rounded-[10px] border border-v-line-strong bg-white px-5 py-3 text-[14.5px] font-semibold text-v-fg transition-colors hover:bg-v-bg";

function TryAgainButton({ label, badge, onClick }: { label: string; badge?: string; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="inline-flex items-center gap-2.5 rounded-[10px] bg-v-accent px-5 py-3 text-[14.5px] font-semibold text-white transition-colors hover:bg-v-accent-deep"
    >
      {label.startsWith("Sign up") ? null : <RotateCcw className="size-4" strokeWidth={2.2} />}
      {label}
      {badge ? <span className="rounded-[6px] bg-white/20 px-2 py-0.5 text-[12.5px] font-medium">{badge}</span> : null}
      {label.startsWith("Sign up") ? <ArrowRight className="size-4" strokeWidth={2.2} /> : null}
    </button>
  );
}
