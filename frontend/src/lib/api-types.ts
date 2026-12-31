export type UserRole = "super_admin" | "admin" | "member";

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
  must_change_password?: boolean;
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

export interface CheckEmailResult {
  exists: boolean;
  already_in_org: boolean;
  can_join: boolean;
}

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
      /** Mid-call switch: audio LID, DLS, or both. */
      switch_mode?: "lid" | "dls" | "hybrid";
      /** Minimum speech seconds before audio LID runs (lid/hybrid). */
      lid_min_seconds?: number;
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

export type CallResponseStatus = "pending" | "answered" | "busy" | "no_answer" | "failed" | "cancelled";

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
}

export interface CampaignCsvUploadResponse {
  source_id: string;
  filename: string;
  contact_rows: number;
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
