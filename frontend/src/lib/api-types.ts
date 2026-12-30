/** Organisation roles (see GET /rbac/roles for labels and permissions). */
export type UserRole =
  | "super_admin"
  | "admin"
  | "member"
  | "campaign_manager"
  | "agent_builder"
  | "analyst"
  | "auditor";

export interface OrganisationSummary {
  org_id: string;
  name: string;
  role: UserRole;
}

export interface LoginResponse {
  status: string;
  message: string;
  access_token: string;
  token_type: string;
  org_id: string;
  role: string;
  name?: string | null;
  organisations: OrganisationSummary[];
  is_first_login?: boolean;
}

export interface UserProfile {
  email: string;
  name?: string | null;
  org_id: string;
  role: UserRole;
  organisation_name?: string;
  organisations: OrganisationSummary[];
  created_at?: string;
}

export interface MemberListItem {
  email: string;
  role: UserRole;
  created_at?: string;
}

export interface MemberListResponse {
  status: string;
  members: MemberListItem[];
  count: number;
}

export interface UserOrganisationsResponse {
  status: string;
  organisations: OrganisationSummary[];
  count: number;
}

/** What the sign-in and sign-up pages may offer on this instance. */
export interface AuthOptions {
  email_enabled: boolean;
  /** Sign-up needs a code emailed to the address first. */
  email_verification_required: boolean;
}

/** A right sign-up code: a one-time proof of the address for `signup`. */
export interface SignupVerification {
  status: string;
  email_verification_token: string;
  expires_in: number;
  account_exists: boolean;
}

/** Reply to a code request: the same for every address. */
export interface CodeSent {
  status: string;
  message: string;
  expires_in: number;
  resend_after: number;
}

/** A usable reset link: whose it is and when it stops working. */
export interface ResetLinkCheck {
  email: string;
  expires_at: string;
}

/** A reset signs in, unless the account has no usable organisation. */
export type ResetPasswordResult = Omit<LoginResponse, "access_token"> & { access_token: string | null };

/** One language's STT / TTS / LLM provider settings. */
export interface AgentModelStack {
  stt_config: Record<string, unknown>;
  tts_config: Record<string, unknown>;
  llm_config: Record<string, unknown>;
}

/** Per-language stacks keyed by canonical language id. */
export type AgentLanguageModels = Record<string, AgentModelStack>;

export interface AgentApiResponse {
  agent_id: string;
  org_id: string;
  name: string;
  status: "active" | "archived";
  archived: boolean;
  agent_category: "telephony" | "websocket";
  created_by: string;
  linked_phone_number: string | null;
  telephony: {
    provider: string;
    application_id: string;
    answer_url: string;
    hangup_url?: string | null;
  } | null;
  config: {
    schema_version: number;
    prompts: {
      system_prompt: string;
      greeting_message: string;
    };
    behaviour: Record<string, unknown>;
    language: {
      primary: string;
      secondary: string[];
    };
    /** Per-language STT/TTS/LLM stacks (keyed by canonical language id). */
    models: AgentLanguageModels;
    knowledge_base: {
      enabled: boolean;
      mode?: "tool" | "context";
      document_ids: string[];
      top_k: number;
    };
    custom_variables?: Record<string, string>;
    /** What the agent is for (a scheme agent with its intent, or a city survey), if picked. */
    use_case?: AgentUseCase | null;
  };
  created_at?: string;
  updated_at?: string;
}

export interface AgentCreatePayload {
  name: string;
  agent_category: "telephony" | "websocket";
  telephony_provider?: string | null;
  config: AgentApiResponse["config"];
  archived?: boolean;
}

export interface PhoneNumberItem {
  phone_number: string;
  provider: string;
  org_id: string;
  agent_id?: string | null;
  created_at?: string;
  updated_at?: string;
  last_link_action?: "attached" | "detached" | "imported" | string | null;
  last_link_agent_id?: string | null;
  last_link_by_email?: string | null;
  last_link_at?: string | null;
}

export interface PhoneNumberInventoryResponse {
  status: string;
  numbers: string[];
}

export type PhoneNumberActivityAction = "imported" | "attached" | "detached" | "removed" | string;

export interface PhoneNumberActivityItem {
  phone_number: string;
  provider: string;
  action: PhoneNumberActivityAction;
  agent_id?: string | null;
  agent_name?: string | null;
  by_email?: string | null;
  at: string;
}

export interface PhoneNumberActivityResponse {
  events: PhoneNumberActivityItem[];
  total: number;
  limit: number;
  offset: number;
}

export type CallLogStatus = "initiated" | "ringing" | "failed" | "in_progress" | "completed";

export type CallType = "inbound" | "outbound" | "web";

/** What a scheme agent's calls are for. */
export type SchemeIntent = "awareness" | "discovery" | "enrolment" | "utilisation" | "support" | "feedback";

export interface AgentUseCase {
  /** Agents saved before intents existed come back as "scheme_discovery"; read them through `normaliseUseCase`. */
  type: "scheme" | "city_survey";
  intent?: SchemeIntent | null;
  scheme_ids: string[];
  survey_id?: string | null;
}

export type CallResponseStatus = "pending" | "answered" | "busy" | "no_answer" | "voicemail" | "failed" | "cancelled";

export interface OutboundCallRequest {
  agent_id: string;
  to_number: string;
  from_number?: string;
  custom_variables?: Record<string, unknown>;
}

export interface OutboundCallResponse {
  /** Null for providers that register the CallLog on media connect (e.g. VI). */
  call_id?: string | null;
  status: CallLogStatus;
  provider_call_sid?: string | null;
  from_number: string;
  to_number: string;
  agent_id: string;
  custom_variables: Record<string, unknown>;
}

export interface WebCallRegisterRequest {
  agent_id: string;
  custom_variables?: Record<string, unknown>;
}

export interface WebCallRegisterResponse {
  call_id: string;
  status: CallLogStatus;
  call_type: CallType;
  agent_id: string;
  custom_variables: Record<string, unknown>;
}

export type KnowledgeDocumentStatus = "processing" | "ready" | "failed";

export interface KnowledgeDocumentItem {
  document_id: string;
  org_id: string;
  original_filename: string;
  status: KnowledgeDocumentStatus;
  chunk_count?: number | null;
  embedding_model?: string | null;
  storage_key?: string | null;
  error_message?: string | null;
  created_at: string;
  updated_at: string;
}

export interface CallLogItem {
  call_id: string;
  org_id: string;
  agent_id: string;
  agent_name?: string | null;
  call_type: CallType;
  status: CallLogStatus;
  call_response?: CallResponseStatus | null;
  from_number: string;
  to_number: string;
  telephony_provider?: string | null;
  provider_call_sid?: string | null;
  custom_variables: Record<string, unknown>;
  created_at?: string | null;
  updated_at?: string | null;
  start_time_utc?: string | null;
  end_time_utc?: string | null;
  duration?: number | null;
  /** System (Pipecat AudioBuffer) recording. */
  recording_url?: string | null;
  /** Carrier / provider recording (parallel artifact). */
  provider_recording_url?: string | null;
  transcript_url?: string | null;
  error_message?: string | null;
  campaign_id?: string | null;
  campaign_name?: string | null;
  queued_run_id?: string | null;
  contact_id?: string | null;
  /** Outcome, sentiment, summary and agent feedback. Viewers get outcome only. */
  analysis?: CallAnalysis | null;
  /** "synthetic_mock" for made-up test transcripts from the mock provider. */
  transcript_source?: string | null;
  /** When the callee picked up (phone calls). Status stays "ringing" until the call ends. */
  answered_at_utc?: string | null;
  /** Why the call ended, when known (e.g. "LINES_BUSY" when the carrier refused it). */
  end_reason?: string | null;
  /** Placed on the sandbox's shared number (VoicEra's own telephony account). */
  platform_telephony?: boolean;
}

export type CallOutcome =
  | "interested"
  | "not_interested"
  | "callback"
  | "wrong_person"
  | "no_answer"
  | "unclear"
  | "will_apply"
  | "already_enrolled"
  | "informed"
  | "issue_reported"
  | "no_issue"
  | "survey_completed"
  | "survey_partial"
  | "survey_declined";

export interface CallAnalysis {
  outcome: CallOutcome;
  outcome_label: string;
  analysed_at?: string | null;
  sentiment?: "positive" | "neutral" | "negative";
  summary?: string;
  feedback?: string[];
  feedback_codes?: string[];
  /** "llm" (the organisation's OpenAI key) or "rules" (built-in, offline). */
  engine?: "llm" | "rules";
  transcript_source?: string | null;
  /** Problem types the caller mentioned. */
  issues?: string[];
  /** The other intent whose path the call took (e.g. an awareness call that became support). */
  switched_to?: SchemeIntent | null;
  /** City survey answers, keyed by question id (rating 1-5, yes/no, or short text). */
  survey?: {
    survey_id: string;
    answers: Record<string, number | boolean | string>;
    answered: number;
    questions: number;
    themes: string[];
  } | null;
}

export interface CallLogListResponse {
  calls: CallLogItem[];
  limit: number;
  offset: number;
  total: number;
}

/** turns[] has two entries per turn_number: a "started" record and a
 * "duration_secs/was_interrupted" record written when the turn ends. */
export interface CallMetricsTurnRecord {
  turn_number: number;
  started?: boolean;
  duration_secs?: number;
  was_interrupted?: boolean;
}

export interface CallMetricsTtfbEntry {
  processor: string;
  model: string;
  start_time: number;
  duration_secs: number;
  /** Pipeline role stamped at write time (stt/llm/tts). Prefer over name heuristics. */
  stage?: "stt" | "llm" | "tts";
}

/** breakdowns[] aligns positionally with turns[] (breakdowns[i] ↔ turn_number i+1).
 * A null user_turn_start_time means the entry is bot-initiated speech (e.g. an
 * opening greeting), not a real user turn. */
export interface CallMetricsBreakdown {
  ttfb: CallMetricsTtfbEntry[];
  text_aggregation?: { processor: string; start_time: number; duration_secs: number } | null;
  user_turn_start_time?: number | null;
  user_turn_secs?: number | null;
  function_calls?: unknown[];
}

export interface CallMetricsResponse {
  call_id: string;
  org_id: string;
  recorded_at: string;
  summary: {
    turn_count?: number;
    interrupted_turn_count?: number;
    user_bot_latency_avg_secs?: number;
    user_bot_latency_min_secs?: number;
    user_bot_latency_max_secs?: number;
    /** Computed server-side (not stored) from the ttfb breakdowns at read
     * time: the sum of whichever of avg_stt/avg_tts/avg_llm are available. */
    avg_stt_secs?: number | null;
    avg_tts_secs?: number | null;
    avg_llm_secs?: number | null;
    avg_latency_secs?: number | null;
    [key: string]: unknown;
  };
  transport?: {
    start_time?: number;
    bot_connected_secs?: number | null;
    client_connected_secs?: number;
    [key: string]: unknown;
  } | null;
  turns: CallMetricsTurnRecord[];
  latencies: {
    first_bot_speech_secs?: number;
    user_to_bot_secs?: number[];
    breakdowns?: CallMetricsBreakdown[];
    [key: string]: unknown;
  };
}

/** LLM-backed transcript translation result. Cached server-side beside the transcript. */
export interface CallTranslateResponse {
  translated_text: string;
  target_lang: string;
}

export interface ProviderAuthResponse {
  org_id: string;
  provider: string;
  auth: Record<string, unknown>;
  created_at?: string;
  updated_at?: string;
}

export type CampaignState = "created" | "syncing" | "running" | "paused" | "completed" | "failed";

export interface CampaignApiResponse {
  campaign_id: string;
  org_id: string;
  name: string;
  agent_id: string;
  /** Snapshot of agent telephony provider at campaign create. */
  telephony_provider?: string | null;
  source_type: string;
  source_id: string;
  state: CampaignState;
  total_rows: number;
  processed_rows: number;
  failed_rows: number;
  rate_limit_per_second: number;
  retry_config: Record<string, unknown>;
  orchestrator_metadata: Record<string, unknown>;
  from_number?: string | null;
  created_by?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  started_at?: string | null;
  completed_at?: string | null;
  /** "sandbox_daily_limit" when the sandbox paused it for today's phone time, "user" when paused by hand. */
  paused_reason?: string | null;
  paused_message?: string | null;
  /** When a campaign the sandbox paused for today's phone time resumes by itself. */
  resume_after?: string | null;
  /** Runs on the sandbox's shared number. */
  platform_telephony?: boolean;
}

export interface CampaignCsvUploadResponse {
  source_id: string;
  /** "secure_contacts" when numbers were hashed and encrypted on upload. */
  source_type?: string;
  filename: string;
  contact_rows: number;
  new_contacts?: number;
  protected?: boolean;
}

export interface CampaignRetryConfig {
  enabled: boolean;
  max_retries: number;
  retry_delay_seconds: number;
  retry_on_busy: boolean;
  retry_on_no_answer: boolean;
  retry_on_voicemail: boolean;
}

export interface CampaignScheduleSlot {
  day_of_week: number;
  start_time: string;
  end_time: string;
}

export interface CampaignScheduleConfig {
  enabled: boolean;
  timezone: string;
  slots: CampaignScheduleSlot[];
}

/** Core Vodafone OBD createCampaign fields (VI bulk campaigns). */
export interface ObdCampaignConfig {
  description: string;
  fromdate: string;
  todate: string;
  fromtime: string;
  totime: string;
  dialtimeout: number;
  retrycount: number;
  retryintervalvalue: number;
  retryintervaltype?: number;
}

export interface CreateCampaignPayload {
  name: string;
  agent_id: string;
  source_type: string;
  source_id: string;
  rate_limit_per_second?: number;
  max_concurrency?: number;
  from_number?: string | null;
  retry_config?: CampaignRetryConfig;
  schedule_config?: CampaignScheduleConfig;
  obd_config?: ObdCampaignConfig;
}

/** GET /campaign/{id}/runs returns raw call-log dicts server-side — only a
 * loose shape is guaranteed, so treat unlisted fields as unknown. */
export interface CampaignRunItem {
  call_id?: string;
  to_number?: string;
  from_number?: string;
  status?: string;
  call_response?: string | null;
  duration?: number | null;
  created_at?: string | null;
  agent_id?: string;
  agent_name?: string | null;
  campaign_id?: string | null;
  campaign_name?: string | null;
  recording_url?: string | null;
  provider_recording_url?: string | null;
  transcript_url?: string | null;
  answered_at_utc?: string | null;
  end_time_utc?: string | null;
  end_reason?: string | null;
  [key: string]: unknown;
}

export interface CampaignRunsListResponse {
  calls: CampaignRunItem[];
  limit: number;
  offset: number;
  total: number;
}

export interface CampaignProgressResponse {
  campaign_id: string;
  state: CampaignState;
  total_rows: number;
  processed_rows: number;
  failed_rows: number;
  progress_percentage: number;
  rate_limit?: number | null;
  started_at?: string | null;
  completed_at?: string | null;
}

export interface CampaignAnalyticsResponse {
  campaign_id: string;
  state: CampaignState;
  total_rows: number;
  processed_rows: number;
  failed_rows: number;
  progress_percentage: number;
  calls_attempted: number;
  calls_connected: number;
  connection_rate: number;
  total_duration_seconds: number;
  average_duration_seconds: number;
  by_call_response: Record<string, number>;
}

export interface ObdReportSummary {
  attempted: number;
  connected: number;
  timeout: number;
  line_drop: number;
  connection_rate: number;
  average_duration_seconds: number;
}

export interface ObdReportRow {
  provider_call_id?: string | null;
  phone?: string | null;
  dial_status?: string | null;
  when?: string | null;
  duration_seconds?: number | null;
  recording_url?: string | null;
  circle?: string | null;
  operator?: string | null;
  campaign_id?: string | null;
  campaign_name?: string | null;
}

export interface ObdReportResponse {
  summary: ObdReportSummary;
  rows: ObdReportRow[];
}

export interface ObdCampaignStatus {
  campaign_id?: string | null;
  campaign_name?: string | null;
  campaign_type?: string | null;
  current_status?: string | null;
  total_base_received?: number | null;
  total_call_initiated?: number | null;
  total_calls_connected?: number | null;
  total_calls_not_connected?: number | null;
  remaining_in_queue?: number | null;
  success_rate_percentage?: number | null;
  retry_interval?: string | null;
  retry_within?: number | null;
  retry_attempts?: number | null;
  created_time?: string | null;
  window?: string | null;
  end_date?: string | null;
}

export interface ObdCampaignStatusResponse {
  statuses: ObdCampaignStatus[];
}

export interface AgentCallCount {
  agent_id: string | null;
  agent_name: string | null;
  call_count: number;
}

export interface ModelUsageEntry {
  model: string | null;
  provider: string | null;
  call_count: number;
}

export interface ModelUsageSummary {
  stt: ModelUsageEntry | null;
  tts: ModelUsageEntry | null;
  llm: ModelUsageEntry | null;
}

export interface CallAnalyticsResponse {
  calls_attempted: number;
  calls_connected: number;
  calls_failed: number;
  connection_rate: number;
  total_duration_seconds: number;
  average_duration_seconds: number;
  trend_vs_last_week_pct: number | null;
  agent_performance: AgentCallCount[];
  model_usage: ModelUsageSummary;
}

// ---------------------------------------------------------------------------
// Copilot
// ---------------------------------------------------------------------------

export interface CopilotContext {
  route?: string;
  agent_id?: string;
  call_id?: string;
  campaign_id?: string;
}

export interface CopilotToolCallRecord {
  tool: string;
  arguments: Record<string, unknown>;
  ok: boolean;
  summary?: string | null;
}

export interface CopilotAttachmentRef {
  attachment_id: string;
  content_type: string;
  original_filename: string;
}

export interface CopilotMessage {
  role: "user" | "assistant";
  content: string;
  created_at: string;
  tool_calls: CopilotToolCallRecord[];
  attachments?: CopilotAttachmentRef[];
}

export interface CopilotConversationSummary {
  conversation_id: string;
  title: string;
  created_at: string;
  updated_at: string;
}

export interface CopilotConversationDetail {
  conversation_id: string;
  org_id: string;
  title: string;
  messages: CopilotMessage[];
  created_at: string;
  updated_at: string;
}

export interface CopilotAgentDraftConfirmResponse {
  agent_id: string;
  name: string;
  status: string;
}

export interface CopilotCampaignDraftConfirmResponse {
  campaign_id: string;
  name: string;
  state: string;
}

export interface CopilotVoiceSessionCreateResponse {
  session_id: string;
  ws_path: string;
  conversation_id: string | null;
}

/** One parsed Copilot SSE event (see apps/api/app/services/copilot/engine.py). */
export type CopilotStreamEvent =
  | { type: "start"; conversation_id: string | null }
  | { type: "token"; text: string }
  | { type: "tool_call"; tool: string; arguments: Record<string, unknown> }
  | { type: "tool_result"; tool: string; ok: boolean; data: unknown }
  | { type: "done"; conversation_id: string | null; text: string }
  | { type: "error"; message: string }
  /** The model provider rate-limited this request and the engine is
   * automatically waiting out its own stated retry time before trying
   * again — shown as live status, not an error, since it usually recovers. */
  | { type: "retry_wait"; seconds: number; message: string };

/** A resource an audit event concerns; `name` is as it was when the event was recorded. */
export interface AuditResource {
  type: string;
  id: string;
  name?: string | null;
}

/** One audit log entry (`GET /events`). */
export interface AuditEvent {
  id: string;
  v: number;
  org_id: string;
  type: string;
  ts: string;
  source: string;
  actor: { type: "user" | "service" | "system"; id: string; role?: string | null };
  target?: AuditResource | null;
  /** Other resources the event concerns, e.g. the call's agent and campaign. */
  related: AuditResource[];
  outcome: "success" | "failure";
  data: Record<string, unknown>;
}

export interface AuditEventListResponse {
  events: AuditEvent[];
  next_cursor: string | null;
}

export interface AuditEventType {
  name: string;
  description: string;
}
