import { apiFetch } from "./http";

/** No-login demo builder: see apps/api/app/routers/try_agent.py and app/services/demo/. */

export interface DemoTemplate {
  template_id: string;
  name: string;
  /** ANSWER, INFORM, GUIDE, REMIND, COLLECT or RESOLVE. */
  job: string;
  description: string;
  example_uses: string;
  q1: string;
  q2: string;
  q3: string;
}

export interface DemoSector {
  sector_id: string;
  name: string;
  description: string;
  example_topics: string;
}

export interface TryLanguage {
  code: string;
  name: string;
  native: string;
  beta?: boolean;
  /** A test call works in this language on this server right now. */
  call_ready?: boolean;
}

export function canCall(language: TryLanguage | undefined): boolean {
  return Boolean(language) && language?.call_ready !== false;
}

/** Phone test calls on this server: VoicEra's own numbers, shown masked. */
export interface TryPhoneInfo {
  /** Before sign-in (the public builder). */
  available: boolean;
  /** After sign-in (the Package Builder in the sandbox). */
  workspace_available: boolean;
  caller_id: string | null;
  workspace_caller_id: string | null;
  free_calls: number;
}

export interface TryCatalogue {
  kb_version: string;
  templates: DemoTemplate[];
  sectors: DemoSector[];
  languages: TryLanguage[];
  demo_language: string;
  max_call_seconds: number;
  phone?: TryPhoneInfo;
}

export interface DemoRole {
  role_id: string | null;
  you_are: string;
  try_asking: string;
}

export interface DemoService {
  card_id: string;
  title: string;
  steps: string;
  documents: string;
  fee_and_time: string;
  where_to_go: string;
  status: string;
}

export interface DemoCardRow {
  card_id: string;
  title: string;
  type: string;
  status: string;
}

/** What the first two questions show for a template and sector. */
export interface DemoSources {
  template_id: string;
  sector_id: string;
  kb_version: string;
  cards: {
    count: number;
    verified: number;
    partly_verified: number;
    preview: DemoCardRow[];
    /** Every card for the sector, in sheet order. */
    items?: DemoCardRow[];
    /** The cards that suit the use case, best first; empty when all of them do. */
    suggested?: string[];
  };
  flows: { flow_id: string; name: string }[];
  record: { record_id: string; person: string; details: string; date_or_ref: string } | null;
  role: DemoRole;
  helpline: string | null;
  announcement?: string;
  audience?: string;
  reminder?: string;
  survey?: { flow_id: string | null; questions: string[] };
  complaints?: { flow_id: string; name: string; goes_to: string }[];
  services?: DemoService[];
  service_match?: string | null;
  /** Find help nearby: the sector's organisations, each with the states it serves. */
  organisations?: { org_id: string; name: string; org_type: string; states_served: string[]; what_they_do: string; cost_to_caller: string }[];
}

/** The visitor's answers; the server builds the agent from these ids only. */
export interface DemoAnswers {
  template_id: string;
  sector_id: string;
  /** The language it opens the call in. */
  language: string;
  /** Up to two more it follows the caller into. */
  extra_languages?: string[];
  topic?: string;
  sample_knowledge?: boolean;
  /** Sample cards the visitor unticked. */
  excluded_cards?: string[];
  source_ids?: string[];
  announcement?: string;
  audience?: string;
  reminder?: string;
  if_cant_make_it?: "reschedule" | "helpline";
  survey_questions?: string[];
  complaint_flows?: string[];
  service_card_id?: string;
  /** Guides: the services it walks people through (several, or all). */
  service_card_ids?: string[];
}

export interface RouteResult {
  template_id: string | null;
  sector_id: string | null;
  topic: string;
  language: string | null;
  confidence: number;
  ask_next: "q1" | "q2" | "q3" | null;
  reason: string;
  source: "model" | "keywords";
}

export interface AddedSource {
  source_id: string;
  kind: "upload" | "link";
  name: string;
  card_count: number;
  titles: string[];
}

export interface TryStack {
  stt: string;
  llm: string;
  tts: string;
}

export interface TryAgent {
  name: string;
  template: { template_id: string; name: string; job: string };
  sector: { sector_id: string; name: string };
  language: string;
  /** Opening greeting in the call language (editable). */
  greeting: string;
  /** The same greeting in English (null when the agent speaks English). */
  greeting_english: string | null;
  /** The AI and demo notice, always spoken with the greeting. */
  notice: string;
  opening: string;
  opening_english: string | null;
  cards: number;
  session_cards: number;
  flows: number;
  role: DemoRole;
  kb_version: string;
  stack: TryStack | null;
  stack_error?: string;
}

export interface TryPrepared {
  org_id: string;
  agent_id: string;
  preview_token: string;
  expires_at: string;
  max_call_seconds: number;
  stack: TryStack;
  opening: string;
  /** Signed out: the visitor's free tries after this one (null when signed in). */
  allowance?: TryAllowance | null;
}

/** What a signed-out visitor has left on the public builder (the server enforces it). */
export interface TryAllowance {
  browser: { limit: number; used: number; left: number; resets_at: string | null };
  phone: { limit: number; used: number; left: number; retries_left: number };
}

export type TryDelivery = "browser" | "phone";

export interface CallRecordField {
  key: string;
  label: string;
  kind: string;
  value: string | string[] | null;
}

export interface TryCallSummary {
  fields: CallRecordField[];
  recorded_by_agent: boolean;
  flows: { flow_id: string; name: string }[];
  cards: { card_id: string; title: string }[];
  gaps: string[];
  steps: { flow_id: string; step: number }[];
}

export interface CallProgress {
  active_flow: string | null;
  step: number | null;
  turns: { at: string; tool: string; flow_id: string | null; step: number | null }[];
}

export interface CallRef {
  agent_id: string;
  preview_token: string;
  call_id: string;
}

// A random id for this browser, so the free tries (and the agents built with
// them) belong to this visitor and not to everyone on the same network.
const VISITOR_KEY = "voicera.visitor";
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

function newUuid(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") return crypto.randomUUID();
  const b = new Uint8Array(16);
  crypto.getRandomValues(b);
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  const h = Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

export function visitorId(): string {
  try {
    let id = localStorage.getItem(VISITOR_KEY);
    if (!id || !UUID.test(id)) {
      id = newUuid();
      localStorage.setItem(VISITOR_KEY, id);
    }
    return id;
  } catch {
    return "";
  }
}

function visitorHeaders(): Record<string, string> {
  const id = typeof window === "undefined" ? "" : visitorId();
  return id ? { "X-Try-Visitor": id } : {};
}

const post = <T,>(path: string, body: unknown, auth = false) =>
  apiFetch<T>(path, { method: "POST", body: JSON.stringify(body), headers: visitorHeaders() }, auth);

export function getTryCatalogue(): Promise<TryCatalogue> {
  return apiFetch<TryCatalogue>("/try/catalogue", { headers: visitorHeaders() }, false);
}

/** Signed out: the visitor's free browser tries and phone call. */
export function getTryAllowance(): Promise<TryAllowance> {
  return apiFetch<TryAllowance>("/try/allowance", { headers: visitorHeaders() }, false);
}

/** Signed in: move every agent this browser built before signing in into Agents. */
export function claimVisitorAgents(): Promise<{ saved: { agent_id: string; name: string }[]; failed: number }> {
  return post<{ saved: { agent_id: string; name: string }[]; failed: number }>("/try/claim", {}, true);
}

export function getDemoSources(templateId: string, sectorId: string, topic = ""): Promise<DemoSources> {
  const q = new URLSearchParams({ template_id: templateId, sector_id: sectorId, topic });
  return apiFetch<DemoSources>(`/try/sources?${q}`, {}, false);
}

export function routeDescription(text: string): Promise<RouteResult> {
  return post<RouteResult>("/try/route", { text });
}

export function uploadSource(file: File): Promise<AddedSource> {
  const body = new FormData();
  body.append("file", file);
  return apiFetch<AddedSource>("/try/sources/upload", { method: "POST", body }, false);
}

export function addLinkSource(url: string): Promise<AddedSource> {
  return post<AddedSource>("/try/sources/link", { url });
}

export function buildTryAgent(answers: DemoAnswers): Promise<TryAgent> {
  return post<TryAgent>("/try/agent", { answers });
}

/** A callable preview agent. Signed out, a browser agent uses one of the
 * visitor's free tries; ``signedIn`` sends the session so it doesn't. */
export function prepareTryCall(
  answers: DemoAnswers,
  greeting: string | null,
  delivery: TryDelivery = "browser",
  signedIn = false,
  /** The same agent with a new greeting: it doesn't use another try. */
  replaces: { agent_id: string; preview_token: string } | null = null,
): Promise<TryPrepared> {
  return post<TryPrepared>("/try/prepare", { answers, greeting, delivery, ...(replaces ? { replaces } : {}) }, signedIn);
}

/** A browser test call. ``signedIn`` sends the session, so the call counts
 * for the organisation's browser minutes (and is refused once they're used). */
export function registerTryCall(agentId: string, previewToken: string, signedIn = false): Promise<{ call_id: string }> {
  return post<{ call_id: string }>("/try/call", { agent_id: agentId, preview_token: previewToken }, signedIn);
}

export function translateLines(language: string, texts: string[]): Promise<{ english: (string | null)[] }> {
  return post<{ english: (string | null)[] }>("/try/translate", { language, texts });
}

export function getCallProgress(ref: CallRef): Promise<CallProgress> {
  return post<CallProgress>("/try/progress", ref);
}

export function summariseTryCall(
  ref: CallRef,
  transcript: { role: "agent" | "user"; text: string }[],
): Promise<TryCallSummary> {
  return post<TryCallSummary>("/try/summary", { ...ref, transcript });
}

// --- phone test calls -----------------------------------------------------------------

export interface PhoneCallStarted {
  call_id: string;
  status: string;
  /** The visitor's number, masked. */
  to: string;
  caller_id: string;
  max_call_seconds: number;
}

export interface PhoneCallStatus {
  status: string;
  /** How it ended: answered, busy, no_answer, failed or cancelled. */
  response?: string | null;
  answered: boolean;
  ended: boolean;
  seconds: number | null;
  /** Signed out: the call was answered, so the free phone call is now used. */
  counted?: boolean;
  allowance?: TryAllowance | null;
  /** Once the call has ended: what was said. */
  transcript?: { role: "agent" | "user"; text: string }[];
}

/** Call the visitor's phone with their preview agent. Signed in (``workspace``),
 * it calls from the sandbox's number and counts toward the workspace's minutes;
 * signed out, the first call is free and a 403 after that means "sign up". */
export function startPhoneCall(agentId: string, previewToken: string, phone: string, workspace: boolean): Promise<PhoneCallStarted> {
  return post<PhoneCallStarted>(
    workspace ? "/try/phone/workspace" : "/try/phone",
    { agent_id: agentId, preview_token: previewToken, phone },
    workspace,
  );
}

export function getPhoneCallStatus(ref: CallRef): Promise<PhoneCallStatus> {
  return post<PhoneCallStatus>("/try/phone/status", ref);
}

// This browser's free phone call was used (the server is what enforces it; this
// only lets the builder say so up front).
const FREE_PHONE_USED_KEY = "voicera.freePhoneCallUsed";

export function markFreePhoneCallUsed(): void {
  try {
    localStorage.setItem(FREE_PHONE_USED_KEY, "1");
  } catch {
    /* ignore */
  }
}

export function freePhoneCallUsed(): boolean {
  try {
    return localStorage.getItem(FREE_PHONE_USED_KEY) === "1";
  } catch {
    return false;
  }
}

/** Signed in: create the tried agent in the active workspace. */
export function saveTriedAgent(draft: DemoDraft): Promise<{ agent_id: string; name: string }> {
  return post<{ agent_id: string; name: string }>("/try/save", { answers: draft.answers, greeting: draft.greeting ?? null }, true);
}

// --- the agent a visitor built, kept until they sign up or sign in ---------------------
// Saved to their workspace on their first page after signing in (Your sandbox or Agents).

const DEMO_DRAFT_KEY = "voicera.demoDraft";
const DRAFT_TTL_MS = 7 * 24 * 60 * 60 * 1000;

export interface DemoDraft {
  answers: DemoAnswers;
  greeting?: string;
  label: string;
  savedAt: number;
}

function readJson<T>(key: string): T | null {
  try {
    const raw = localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T) : null;
  } catch {
    return null;
  }
}

function remove(key: string): void {
  try {
    localStorage.removeItem(key);
  } catch {
    /* ignore */
  }
}

export function saveDemoDraft(draft: Omit<DemoDraft, "savedAt">): void {
  try {
    localStorage.setItem(DEMO_DRAFT_KEY, JSON.stringify({ ...draft, savedAt: Date.now() }));
  } catch {
    /* storage unavailable: the visitor just starts fresh after sign-in */
  }
}

export function readDemoDraft(): DemoDraft | null {
  const d = readJson<DemoDraft>(DEMO_DRAFT_KEY);
  if (!d || !d.answers?.template_id || !d.answers?.sector_id || !d.answers?.language) return null;
  if (Date.now() - (d.savedAt ?? 0) > DRAFT_TTL_MS) return null;
  return d;
}

export function clearDemoDraft(): void {
  remove(DEMO_DRAFT_KEY);
}

// The earlier scheme-discovery preview kept a different draft; visitors who
// tried it before this release still finish it in the quick setup.
const LEGACY_DRAFT_KEY = "voicera.tryDraft";

export interface TryDraft {
  schemeIds: string[];
  language: string;
  greeting?: string;
  savedAt: number;
}

export function readTryDraft(): TryDraft | null {
  const d = readJson<TryDraft>(LEGACY_DRAFT_KEY);
  if (!d || !Array.isArray(d.schemeIds) || !d.schemeIds.length || typeof d.language !== "string") return null;
  if (Date.now() - (d.savedAt ?? 0) > DRAFT_TTL_MS) return null;
  return d;
}

export function clearTryDraft(): void {
  remove(LEGACY_DRAFT_KEY);
}
