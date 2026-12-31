"""Pydantic request/response schemas for auth and membership."""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    SerializerFunctionWrapHandler,
    field_validator,
    model_serializer,
    model_validator,
)

Role = Literal["super_admin", "admin", "member"]


class UserCreate(BaseModel):
    """Schema for creating a new user and organisation."""

    email: EmailStr
    password: str
    organisation_name: str
    name: Optional[str] = None


class OrganisationSummary(BaseModel):
    """Organisation entry for login / list responses."""

    org_id: str
    name: str
    role: Role


class UserResponse(BaseModel):
    """Schema for authenticated user profile."""

    email: str
    org_id: str
    role: Role
    name: Optional[str] = None
    organisation_name: Optional[str] = None
    organisations: list[OrganisationSummary] = []
    created_at: Optional[str] = None


class UserLogin(BaseModel):
    """Schema for user login."""

    email: EmailStr
    password: str


class UserLoginResponse(BaseModel):
    """Schema for login / switch-organisation response."""

    status: str
    message: str
    access_token: Optional[str] = None
    token_type: Optional[str] = None
    org_id: Optional[str] = None
    role: Optional[Role] = None
    name: Optional[str] = None
    organisations: list[OrganisationSummary] = []
    is_first_login: bool = False
    must_change_password: bool = False


class SetPasswordRequest(BaseModel):
    """Replace a temporary password with the user's own."""

    new_password: str


class SwitchOrganisationRequest(BaseModel):
    """Switch the active organisation in the JWT."""

    org_id: str


class ForgotPasswordRequest(BaseModel):
    """Schema for forgot-password request."""

    email: EmailStr


class ResetPasswordRequest(BaseModel):
    """Schema for password reset with token."""

    token: str
    new_password: str


class SuccessResponse(BaseModel):
    """Generic success response."""

    status: str = "success"
    message: str


class ErrorResponse(BaseModel):
    """Generic error response."""

    status: str = "fail"
    message: str


class MemberInvite(BaseModel):
    """Invite a user into the caller's active organisation."""

    email: EmailStr
    password: str


class MemberJoin(BaseModel):
    """Public self-serve join into an organisation via invite link (org_id as code)."""

    email: EmailStr
    password: str
    org_id: str
    name: Optional[str] = None


class MemberListItem(BaseModel):
    """One membership row for an organisation."""

    email: str
    role: Role
    created_at: Optional[str] = None


class AssignAdminRequest(BaseModel):
    """Promote a member to admin in the active organisation."""

    email: EmailStr


class RemoveMemberRequest(BaseModel):
    """Remove a member from the active organisation."""

    email: EmailStr


class CheckEmailResponse(BaseModel):
    """Invite UI helper: whether email exists and is already in an org."""

    exists: bool
    already_in_org: bool = False
    can_join: bool = True


class ProviderAuthUpsert(BaseModel):
    """Upsert org-scoped credentials for a provider."""

    provider: str
    auth: dict[str, Any]


class ProviderAuthResponse(BaseModel):
    """Stored provider auth for an organisation."""

    org_id: str
    provider: str
    auth: dict[str, Any]
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class BotTokenRequest(BaseModel):
    """Service request: exchange internal key for an org-scoped JWT."""

    org_id: str


class BotTokenResponse(BaseModel):
    """Bot bootstrap: org-scoped JWT for subsequent API calls."""

    access_token: str
    token_type: str = "bearer"
    org_id: str
    role: Role


# ---------------------------------------------------------------------------
# Agents
# ---------------------------------------------------------------------------

AgentCategory = Literal["telephony", "websocket"]
AgentStatus = Literal["active", "archived"]
# Registered telephony provider id (see apps.telephony registry / GET /configuration).
TelephonyProvider = str


class AgentPrompts(BaseModel):
    """Prompt fields stored on an agent."""

    system_prompt: str = ""
    greeting_message: str


class AutomaticCallEnding(BaseModel):
    """Graceful call ending via LLM tool (Pipecat end_conversation pattern)."""

    enabled: bool = False
    graceful_llm_call_ending: bool = False


class VadSettings(BaseModel):
    """Silero VAD thresholds for turn detection (Pipecat VADParams)."""

    confidence: float = Field(default=0.3, ge=0, le=1)
    start_secs: float = Field(default=0.1, ge=0)
    stop_secs: float = Field(default=0.4, ge=0)
    min_volume: float = Field(default=0.5, ge=0, le=1)


class AgentBehaviour(BaseModel):
    """Call / turn behaviour settings (aligned with mono voice-server knobs)."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "interruption_min_words": 2,
                    "user_silence_hangup_seconds": 30,
                    "call_timeout_seconds": 600,
                    "ignore_user_speech_before_greeting": True,
                    "hold_messages": {"en": ["One moment please."]},
                    "hold_message_timeout_seconds": 0.6,
                    "user_online_detection_enabled": False,
                    "user_online_detection_message": "",
                    "user_online_detection_seconds": 10,
                    "user_online_detection_repeats": 1,
                    "user_online_detection_closing_message": "",
                    "automatic_call_ending": {
                        "enabled": True,
                        "graceful_llm_call_ending": True,
                    },
                    "vad": {
                        "confidence": 0.3,
                        "start_secs": 0.1,
                        "stop_secs": 0.4,
                        "min_volume": 0.5,
                    },
                    "vad_idle": {
                        "confidence": 0.3,
                        "start_secs": 0.1,
                        "stop_secs": 0.4,
                        "min_volume": 0.5,
                    },
                }
            ]
        }
    )

    interruption_min_words: int = Field(
        default=0,
        ge=0,
        description=(
            "Minimum STT words before the caller can interrupt the agent. "
            "0 = Silero VAD only (no word/transcript turn-start gate)."
        ),
    )
    user_silence_hangup_seconds: float | None = Field(
        default=None,
        ge=0,
        description="Hang up after this many seconds of user silence (null = disabled).",
    )
    call_timeout_seconds: float | None = Field(
        default=None,
        ge=0,
        description="Maximum call duration in seconds (null = no hard limit).",
    )
    ignore_user_speech_before_greeting: bool = Field(
        default=False,
        description="Ignore caller speech until the greeting has finished playing.",
    )
    hold_messages: dict[str, list[str]] = Field(
        default_factory=dict,
        description=(
            "Hold/thinking phrases keyed by language id. "
            "A bare list is still accepted and treated as the default for every language."
        ),
    )
    hold_message_timeout_seconds: float | None = Field(
        default=None,
        ge=0,
        description="Seconds to wait after LLM inference starts before playing a single hold message (null = disabled).",
    )

    @field_validator("hold_messages", mode="before")
    @classmethod
    def _coerce_hold_messages(cls, value: object) -> object:
        if value is None:
            return {}
        if isinstance(value, list):
            # Legacy flat list → shared default bucket.
            return {"": [str(m) for m in value]}
        if isinstance(value, dict):
            return {
                str(lang): [str(m) for m in (msgs or [])]
                for lang, msgs in value.items()
                if isinstance(msgs, list)
            }
        return {}
    user_online_detection_enabled: bool = Field(
        default=False,
        description="Prompt the caller after silence following bot speech.",
    )
    user_online_detection_message: str = Field(
        default="",
        description="Prompt played when checking if the user is still online.",
    )
    user_online_detection_seconds: float | None = Field(
        default=None,
        ge=0,
        description="Seconds of silence after bot speech before the online-detection prompt.",
    )
    user_online_detection_repeats: int | None = Field(
        default=None,
        ge=1,
        description="How many times to speak the online-detection prompt in one silence cycle.",
    )
    user_online_detection_closing_message: str = Field(
        default="",
        description="Spoken after the last online-detection prompt, before hangup.",
    )
    automatic_call_ending: AutomaticCallEnding = AutomaticCallEnding()
    vad: VadSettings = VadSettings()
    vad_idle: VadSettings = VadSettings()


LanguageSwitchMode = Literal["lid", "dls", "hybrid"]


class AgentLanguage(BaseModel):
    """Primary and secondary languages for the agent."""

    primary: str
    secondary: list[str] = []
    switch_mode: LanguageSwitchMode = Field(
        default="dls",
        description=(
            "How mid-call language switches happen when secondary languages "
            "are configured: audio LID, DLS, or both (hybrid)."
        ),
    )
    lid_min_seconds: float = Field(
        default=1.0,
        ge=0.5,
        le=10.0,
        description=(
            "Minimum speech seconds before audio LID runs. "
            "Used when switch_mode is lid or hybrid."
        ),
    )

    @field_validator("switch_mode", mode="before")
    @classmethod
    def _legacy_llm_tool(cls, value: object) -> object:
        if str(value or "").strip().lower() == "llm_tool":
            return "dls"
        return value


KnowledgeBaseMode = Literal["tool", "context"]


class AgentKnowledgeBase(BaseModel):
    """Optional knowledge-base attachment."""

    enabled: bool = False
    mode: KnowledgeBaseMode = "context"
    document_ids: list[str] = []
    top_k: int = Field(default=5, ge=1, le=10)


class AgentModels(BaseModel):
    """STT / TTS / LLM configs (non-secret fields only)."""

    stt_config: dict[str, Any]
    tts_config: dict[str, Any]
    llm_config: dict[str, Any]


def _looks_like_model_stack(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and "stt_config" in value
        and "tts_config" in value
        and "llm_config" in value
    )


def _is_language_keyed_models(models: Any) -> bool:
    """True when ``models`` is ``{lang_id: AgentModels}`` rather than a flat stack."""
    if not isinstance(models, dict) or not models or _looks_like_model_stack(models):
        return False
    return any(_looks_like_model_stack(value) for value in models.values())


class TtsPreviewRequest(BaseModel):
    """Preview request: the unsaved TTS config plus text to speak."""

    tts_config: dict[str, Any]
    language: str
    text: str


class AgentConfigPayload(BaseModel):
    """Typed agent behaviour + AI config blob."""

    schema_version: int = 1
    prompts: AgentPrompts
    behaviour: AgentBehaviour = AgentBehaviour()
    language: AgentLanguage
    # Per-language STT/TTS/LLM stacks, keyed by canonical language id.
    models: dict[str, AgentModels]
    knowledge_base: AgentKnowledgeBase = AgentKnowledgeBase()
    custom_variables: dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "Named variables available at call time; values are defaults "
            "overridden by per-call custom_variables on outbound calls."
        ),
    )

    @model_validator(mode="before")
    @classmethod
    def coerce_models_shape(cls, data: Any) -> Any:
        """Accept legacy shapes and normalize to language-keyed ``models``.

        * Preferred: ``models: {lang: {stt, tts, llm}}``
        * Legacy flat: ``models: {stt, tts, llm}`` → one entry per configured language
        * Legacy ``language_models`` map is folded into ``models``
        """
        if not isinstance(data, dict):
            return data

        coerced = dict(data)
        language = coerced.get("language") or {}
        primary = ""
        secondary: list[str] = []
        if isinstance(language, dict):
            primary = str(language.get("primary") or "").strip()
            raw_secondary = language.get("secondary") or []
            if isinstance(raw_secondary, list):
                secondary = [
                    str(lang).strip()
                    for lang in raw_secondary
                    if str(lang or "").strip()
                ]

        def _configured_langs() -> list[str]:
            out: list[str] = []
            for lang in [primary, *secondary]:
                if lang and lang not in out:
                    out.append(lang)
            return out

        def _fill_missing(stacks: dict[str, Any]) -> dict[str, Any]:
            """Copy primary stack into missing secondary slots (legacy docs)."""
            filled = dict(stacks)
            seed = filled.get(primary) or next(
                (v for v in filled.values() if _looks_like_model_stack(v)),
                None,
            )
            if seed is None:
                return filled
            for lang in _configured_langs():
                if lang not in filled:
                    filled[lang] = seed
            return filled

        language_models = coerced.pop("language_models", None)
        models = coerced.get("models")

        # Prefer a full language map over a flat primary alias when both exist
        # (older documents stored language_models + mirrored flat models).
        if isinstance(language_models, dict) and language_models:
            if _looks_like_model_stack(models) or models is None:
                coerced["models"] = _fill_missing(language_models)
                return coerced
            if _is_language_keyed_models(models):
                return coerced

        if _is_language_keyed_models(models):
            return coerced

        if _looks_like_model_stack(models):
            if not primary:
                raise ValueError("language.primary is required to normalize flat models")
            coerced["models"] = {lang: models for lang in _configured_langs()}
            return coerced

        return coerced

    @model_validator(mode="after")
    def normalize_models(self) -> AgentConfigPayload:
        """Require a stack for every configured language (primary + secondary)."""
        primary = (self.language.primary or "").strip()
        if not primary:
            return self

        if primary not in self.models:
            raise ValueError(
                f"models must include an entry for primary language {primary!r}"
            )

        missing = [
            lang
            for lang in [primary, *self.language.secondary]
            if (lang or "").strip() and (lang or "").strip() not in self.models
        ]
        if missing:
            raise ValueError(
                "models missing entries for configured languages: "
                + ", ".join(missing)
            )
        return self


class AgentCreateRequest(BaseModel):
    """Create an agent in the caller's active organisation."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "name": "Support Agent",
                    "agent_category": "telephony",
                    "telephony_provider": "vobiz",
                    "config": {
                        "schema_version": 1,
                        "prompts": {
                            "system_prompt": "You are a helpful phone support agent.",
                            "greeting_message": "Hello! How can I help you today?",
                        },
                        "behaviour": {
                            "interruption_min_words": 2,
                            "user_silence_hangup_seconds": 30,
                            "call_timeout_seconds": 600,
                            "ignore_user_speech_before_greeting": True,
                            "hold_messages": {"en": ["One moment please."]},
                            "hold_message_timeout_seconds": 0.6,
                            "user_online_detection_enabled": False,
                            "user_online_detection_message": "",
                            "user_online_detection_seconds": 10,
                            "user_online_detection_repeats": 1,
                            "user_online_detection_closing_message": "",
                            "automatic_call_ending": {
                                "enabled": True,
                                "graceful_llm_call_ending": True,
                            },
                        },
                        "language": {"primary": "en", "secondary": []},
                        "models": {
                            "en": {
                                "stt_config": {
                                    "provider": "deepgram",
                                    "model": "nova-3-general",
                                    "language": "en",
                                },
                                "tts_config": {
                                    "provider": "cartesia",
                                    "model": "sonic-3.5",
                                    "language": "en",
                                    "voice": "3faa81ae-d3d8-4ab1-9e44-e50e46d33c30",
                                    "speed": 1.0,
                                    "volume": 1.0,
                                },
                                "llm_config": {
                                    "provider": "openai",
                                    "model": "gpt-4.1",
                                },
                            }
                        },
                        "knowledge_base": {
                            "enabled": False,
                            "mode": "context",
                            "document_ids": [],
                            "top_k": 5,
                        },
                        "custom_variables": {
                            "customer_name": "",
                            "account_id": "unknown",
                        },
                    },
                }
            ]
        }
    )

    name: str
    agent_category: AgentCategory
    telephony_provider: Optional[TelephonyProvider] = None
    config: AgentConfigPayload


class AgentUpdateRequest(BaseModel):
    """Partial update for an agent in the caller's active organisation."""

    name: Optional[str] = None
    agent_category: Optional[AgentCategory] = None
    telephony_provider: Optional[TelephonyProvider] = None
    config: Optional[AgentConfigPayload] = None
    archived: Optional[bool] = None


class AgentTelephonyAttachment(BaseModel):
    """Provider application attachment (null until telephony slice)."""

    provider: str
    application_id: str
    answer_url: str
    # Optional for agents provisioned before hangup URLs were always set.
    hangup_url: Optional[str] = None


class AgentResponse(BaseModel):
    """Full agent document returned by the API."""

    agent_id: str
    org_id: str
    name: str
    status: AgentStatus
    archived: bool = False
    agent_category: AgentCategory
    created_by: str
    linked_phone_number: Optional[str] = None
    telephony: Optional[AgentTelephonyAttachment] = None
    config: AgentConfigPayload
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


# ---------------------------------------------------------------------------
# Phone numbers
# ---------------------------------------------------------------------------


class PhoneNumberAttachRequest(BaseModel):
    """Attach a phone number to the org inventory and optionally to an agent."""

    phone_number: str
    provider: TelephonyProvider
    agent_id: Optional[str] = None


class PhoneNumberDetachRequest(BaseModel):
    """Detach a phone number from its agent (keeps org inventory row)."""

    phone_number: str


class PhoneNumberRemoveRequest(BaseModel):
    """Remove a phone number from the org inventory (detaches first if needed)."""

    phone_number: str


class PhoneNumberResponse(BaseModel):
    """Phone number inventory document."""

    phone_number: str
    provider: str
    org_id: str
    agent_id: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    last_link_action: Optional[str] = None
    last_link_agent_id: Optional[str] = None
    last_link_by_email: Optional[str] = None
    last_link_at: Optional[str] = None


class PhoneNumberInventoryResponse(BaseModel):
    """Provider account phone numbers (not necessarily in org inventory)."""

    status: str = "success"
    numbers: list[str] = []


class PhoneNumberActivityItem(BaseModel):
    """One append-only phone-number activity event."""

    phone_number: str
    provider: str = ""
    action: str
    agent_id: Optional[str] = None
    agent_name: Optional[str] = None
    by_email: Optional[str] = None
    at: str


class PhoneNumberActivityResponse(BaseModel):
    """Paginated org phone-number activity log."""

    events: list[PhoneNumberActivityItem] = []
    total: int = 0
    limit: int = 50
    offset: int = 0


# ---------------------------------------------------------------------------
# Call logs / outbound calls
# ---------------------------------------------------------------------------

CallLogStatus = Literal[
    "initiated",
    "ringing",
    "failed",
    "in_progress",
    "completed",
]
CallType = Literal["inbound", "outbound", "web"]
CallResponse = Literal[
    "pending",
    "answered",
    "busy",
    "no_answer",
    "failed",
    "cancelled",
]


class OutboundCallRequest(BaseModel):
    """Initiate an outbound call to a customer number."""

    agent_id: str
    to_number: str = Field(..., description="Customer / callee phone number")
    from_number: Optional[str] = Field(
        default=None,
        description="Optional caller ID override",
    )
    custom_variables: dict[str, Any] = Field(
        default_factory=dict,
        description="Arbitrary per-call variables passed to the agent runtime",
    )

    model_config = ConfigDict(
        populate_by_name=True,
        json_schema_extra={
            "examples": [
                {
                    "agent_id": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
                    "to_number": "+14155551234",
                    "from_number": "+14155559999",
                    "custom_variables": {
                        "customer_name": "Jane Doe",
                        "account_id": "ACC-123",
                    },
                }
            ]
        },
    )


class OutboundCallResponse(BaseModel):
    """Response after initiating an outbound call.

    ``call_id`` is null for providers that register the CallLog on media
    connect (e.g. VI) rather than at dial time.
    """

    call_id: Optional[str] = None
    status: CallLogStatus
    provider_call_sid: Optional[str] = None
    from_number: str
    to_number: str
    agent_id: str
    custom_variables: dict[str, Any] = Field(default_factory=dict)


class OutboundCallRegisterRequest(BaseModel):
    """Register an outbound call from the voice runtime stream (no dial)."""

    agent_id: str
    provider_call_sid: str
    from_number: str
    to_number: str = "unknown"


class OutboundCallRegisterResponse(BaseModel):
    """Response after registering an outbound call log."""

    call_id: str
    status: CallLogStatus
    provider_call_sid: str
    call_type: CallType
    from_number: str
    to_number: str
    agent_id: str


class InboundCallRegisterRequest(BaseModel):
    """Register an inbound call from the voice runtime answer webhook."""

    agent_id: str
    provider_call_sid: str
    from_number: str
    to_number: str


class InboundCallRegisterResponse(BaseModel):
    """Response after registering an inbound call."""

    call_id: str
    status: CallLogStatus
    provider_call_sid: str
    call_type: CallType
    from_number: str
    to_number: str
    agent_id: str


class WebCallRegisterRequest(BaseModel):
    """Register a browser websocket session."""

    agent_id: str
    custom_variables: dict[str, Any] = Field(default_factory=dict)


class WebCallRegisterResponse(BaseModel):
    """Response after registering a browser websocket session."""

    call_id: str
    status: CallLogStatus
    call_type: CallType
    agent_id: str
    custom_variables: dict[str, Any] = Field(default_factory=dict)


class CallLogUpdateRequest(BaseModel):
    """Partial update for call artifact URLs, end-of-call timing, or disposition."""

    transcript_url: Optional[str] = None
    recording_url: Optional[str] = None
    provider_recording_url: Optional[str] = Field(
        default=None,
        description="Carrier / provider recording (system AudioBuffer uses recording_url)",
    )
    end_time_utc: Optional[str] = None
    status: Optional[CallLogStatus] = None
    call_response: Optional[CallResponse] = None


class CallMetricsBody(BaseModel):
    """Pipeline metrics payload written at call end."""

    summary: dict[str, Any] = Field(default_factory=dict)
    transport: Optional[dict[str, Any]] = None
    turns: list[dict[str, Any]] = Field(default_factory=list)
    latencies: dict[str, Any] = Field(default_factory=dict)


class CallMetricsResponse(BaseModel):
    """Metrics stored for one call."""

    call_id: str
    org_id: str
    recorded_at: str
    summary: dict[str, Any] = Field(default_factory=dict)
    transport: Optional[dict[str, Any]] = None
    turns: list[dict[str, Any]] = Field(default_factory=list)
    latencies: dict[str, Any] = Field(default_factory=dict)


class CallLogResponse(BaseModel):
    """Full call log document (for future GET endpoints)."""

    call_id: str
    org_id: str
    agent_id: str
    agent_name: Optional[str] = None
    call_type: CallType
    status: CallLogStatus
    call_response: Optional[CallResponse] = None
    from_number: str
    to_number: str
    telephony_provider: Optional[str] = None
    provider_call_sid: Optional[str] = None
    custom_variables: dict[str, Any] = Field(default_factory=dict)
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    start_time_utc: Optional[str] = None
    end_time_utc: Optional[str] = None
    duration: Optional[float] = None
    recording_url: Optional[str] = None
    provider_recording_url: Optional[str] = Field(
        default=None,
        description="Carrier / provider recording URL (parallel to system recording_url)",
    )
    transcript_url: Optional[str] = None
    error_message: Optional[str] = None
    campaign_id: Optional[str] = None
    campaign_name: Optional[str] = None
    queued_run_id: Optional[str] = None


class CallLogListResponse(BaseModel):
    """Paginated call logs for an organisation."""

    calls: list[CallLogResponse] = Field(default_factory=list)
    limit: int
    offset: int
    total: int


class AgentCallCount(BaseModel):
    """One row of the per-agent call-volume breakdown."""

    agent_id: Optional[str] = None
    agent_name: Optional[str] = None
    call_count: int = 0


class ModelUsageEntry(BaseModel):
    """The most-used model for one pipeline stage, ranked by call volume
    (not by how many agents happen to be configured with it)."""

    model: Optional[str] = None
    provider: Optional[str] = None
    call_count: int = 0


class ModelUsageSummary(BaseModel):
    """Most-used STT/TTS/LLM model across the org's calls."""

    stt: Optional[ModelUsageEntry] = None
    tts: Optional[ModelUsageEntry] = None
    llm: Optional[ModelUsageEntry] = None


class CallAnalyticsResponse(BaseModel):
    """Org-wide call analytics: all-time volume plus a trailing-week trend."""

    calls_attempted: int
    calls_connected: int
    calls_failed: int = 0
    connection_rate: float = 0.0
    total_duration_seconds: float = 0.0
    average_duration_seconds: float = 0.0
    trend_vs_last_week_pct: Optional[float] = None
    agent_performance: list[AgentCallCount] = Field(default_factory=list)
    model_usage: ModelUsageSummary = Field(default_factory=ModelUsageSummary)


# ---------------------------------------------------------------------------
# Campaigns
# ---------------------------------------------------------------------------

CampaignState = Literal[
    "created",
    "syncing",
    "running",
    "paused",
    "completed",
    "failed",
]


class RetryConfigRequest(BaseModel):
    enabled: bool = True
    max_retries: int = Field(default=2, ge=0, le=10)
    retry_delay_seconds: int = Field(default=120, ge=30, le=3600)
    retry_on_busy: bool = True
    retry_on_no_answer: bool = True
    retry_on_voicemail: bool = False


class ScheduleSlotRequest(BaseModel):
    day_of_week: int = Field(..., ge=0, le=6, description="0=Monday, 6=Sunday")
    start_time: str = Field(..., pattern=r"^\d{2}:\d{2}$")
    end_time: str = Field(..., pattern=r"^\d{2}:\d{2}$")


class ScheduleConfigRequest(BaseModel):
    enabled: bool = False
    timezone: str = "UTC"
    slots: list[ScheduleSlotRequest] = Field(default_factory=list)


class CircuitBreakerConfigRequest(BaseModel):
    enabled: bool = True
    failure_threshold: float = Field(default=0.5, ge=0.1, le=1.0)
    window_seconds: int = Field(default=300, ge=60, le=3600)
    min_calls_in_window: int = Field(default=5, ge=1, le=100)


class ObdCampaignConfig(BaseModel):
    """Core Vodafone OBD createCampaign fields (VI bulk campaigns)."""

    description: str = "VoicERA VI campaign"
    fromdate: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    todate: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    fromtime: str = Field(..., pattern=r"^\d{2}:\d{2}:\d{2}$")
    totime: str = Field(..., pattern=r"^\d{2}:\d{2}:\d{2}$")
    dialtimeout: int = Field(default=30, ge=1, le=300)
    retrycount: int = Field(default=1, ge=0, le=10)
    retryintervalvalue: int = Field(default=5, ge=1, le=1440)
    retryintervaltype: int = Field(
        default=0,
        ge=0,
        le=2,
        description="0=minutes (VI default)",
    )


class CreateCampaignRequest(BaseModel):
    name: str
    agent_id: str
    source_type: str = "csv"
    source_id: str
    rate_limit_per_second: int = Field(default=1, ge=1, le=20)
    max_concurrency: int = Field(
        default=5,
        ge=1,
        le=20,
        description="Max simultaneous active calls for this campaign",
    )
    from_number: Optional[str] = Field(
        default=None,
        description="Optional caller ID; one number may back many concurrent calls",
    )
    retry_config: Optional[RetryConfigRequest] = None
    schedule_config: Optional[ScheduleConfigRequest] = None
    circuit_breaker: Optional[CircuitBreakerConfigRequest] = None
    obd_config: Optional[ObdCampaignConfig] = Field(
        default=None,
        description="VI OBD createCampaign settings; used when agent provider is vi",
    )


class UpdateCampaignRequest(BaseModel):
    name: Optional[str] = None
    rate_limit_per_second: Optional[int] = Field(default=None, ge=1, le=20)
    max_concurrency: Optional[int] = Field(default=None, ge=1, le=20)
    retry_config: Optional[RetryConfigRequest] = None
    schedule_config: Optional[ScheduleConfigRequest] = None
    circuit_breaker: Optional[CircuitBreakerConfigRequest] = None


class CampaignResponse(BaseModel):
    campaign_id: str
    org_id: str
    name: str
    agent_id: str
    telephony_provider: Optional[str] = Field(
        default=None,
        description="Snapshot of agent telephony provider at campaign create",
    )
    source_type: str
    source_id: str
    state: CampaignState
    total_rows: int = 0
    processed_rows: int = 0
    failed_rows: int = 0
    rate_limit_per_second: int = 1
    retry_config: dict[str, Any] = Field(default_factory=dict)
    orchestrator_metadata: dict[str, Any] = Field(default_factory=dict)
    from_number: Optional[str] = Field(
        default=None,
        description="CLI / DNI frozen at create (override or agent's attached number)",
    )
    created_by: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    started_at: Optional[str] = None
    completed_at: Optional[str] = None


class CampaignCsvUploadResponse(BaseModel):
    """Response after uploading a campaign CSV via multipart form."""

    source_id: str = Field(description="Object storage key; pass as source_id on create")
    filename: str
    contact_rows: int = Field(description="Number of data rows with a phone_number")


class CampaignProgressResponse(BaseModel):
    campaign_id: str
    state: CampaignState
    total_rows: int
    processed_rows: int
    failed_rows: int
    progress_percentage: float
    rate_limit: Optional[int] = None
    started_at: Optional[str] = None
    completed_at: Optional[str] = None


class CampaignAnalyticsResponse(BaseModel):
    """Campaign progress + CallLogs analytics (see ``get_call_analytics``)."""

    campaign_id: str
    state: CampaignState
    total_rows: int = 0
    processed_rows: int = 0
    failed_rows: int = 0
    progress_percentage: float = 0.0
    calls_attempted: int = 0
    calls_connected: int = 0
    connection_rate: float = 0.0
    total_duration_seconds: float = 0.0
    average_duration_seconds: float = 0.0
    by_call_response: dict[str, int] = Field(default_factory=dict)


class ObdReportSummary(BaseModel):
    attempted: int = 0
    connected: int = 0
    timeout: int = 0
    line_drop: int = 0
    connection_rate: float = 0.0
    average_duration_seconds: float = 0.0


class ObdReportRow(BaseModel):
    provider_call_id: Optional[str] = None
    phone: Optional[str] = None
    dial_status: Optional[str] = None
    when: Optional[str] = None
    duration_seconds: Optional[float] = None
    recording_url: Optional[str] = None
    circle: Optional[str] = None
    operator: Optional[str] = None
    campaign_id: Optional[str] = None
    campaign_name: Optional[str] = None


class ObdReportResponse(BaseModel):
    summary: ObdReportSummary
    rows: list[ObdReportRow] = Field(default_factory=list)


class ObdCampaignStatus(BaseModel):
    campaign_id: Optional[str] = None
    campaign_name: Optional[str] = None
    campaign_type: Optional[str] = None
    current_status: Optional[str] = None
    total_base_received: Optional[int] = None
    total_call_initiated: Optional[int] = None
    total_calls_connected: Optional[int] = None
    total_calls_not_connected: Optional[int] = None
    remaining_in_queue: Optional[int] = None
    success_rate_percentage: Optional[float] = None
    retry_interval: Optional[str] = None
    retry_within: Optional[int] = None
    retry_attempts: Optional[int] = None
    created_time: Optional[str] = None
    window: Optional[str] = None
    end_date: Optional[str] = None


class ObdCampaignStatusResponse(BaseModel):
    statuses: list[ObdCampaignStatus] = Field(default_factory=list)


class CampaignRunsListResponse(BaseModel):
    """Paginated campaign call runs."""

    calls: list[CallLogResponse] = Field(default_factory=list)
    limit: int
    offset: int
    total: int


class CampaignCallStatusRequest(BaseModel):
    org_id: str
    call_id: str
    call_response: Optional[str] = None


class RedialCampaignRequest(BaseModel):
    name: str


KnowledgeDocumentStatus = Literal["processing", "ready", "failed"]


class KnowledgeDocumentResponse(BaseModel):
    """Knowledge base document metadata."""

    document_id: str
    org_id: str
    original_filename: str
    status: KnowledgeDocumentStatus
    chunk_count: Optional[int] = None
    embedding_model: Optional[str] = None
    storage_key: Optional[str] = None
    error_message: Optional[str] = None
    created_at: str
    updated_at: str


class KnowledgeUploadResponse(BaseModel):
    """Response after scheduling PDF ingest."""

    document_id: str
    org_id: str
    original_filename: str
    status: KnowledgeDocumentStatus = "processing"


class KnowledgeDeleteResponse(BaseModel):
    """Response after deleting a knowledge document."""

    deleted: bool = True


class KnowledgeRetrieveRequest(BaseModel):
    """Service-to-service RAG retrieval request."""

    org_id: str
    question: str
    document_ids: Optional[list[str]] = None
    top_k: int = Field(default=5, ge=1, le=10)


class KnowledgeChunkResponse(BaseModel):
    """One retrieved knowledge chunk."""

    chunk_id: str
    document_id: Optional[str] = None
    source_filename: Optional[str] = None
    text: str
    distance: Optional[float] = None


class KnowledgeRetrieveResponse(BaseModel):
    """RAG retrieval response."""

    chunks: list[KnowledgeChunkResponse] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Event log (audit)
# ---------------------------------------------------------------------------


class EventActor(BaseModel):
    type: str
    id: str
    role: Optional[str] = None


class EventResource(BaseModel):
    type: str
    id: str
    name: Optional[str] = Field(
        None, description="Name when the event was recorded; omitted when the resource has none"
    )

    @model_serializer(mode="wrap")
    def _omit_missing_name(self, handler: SerializerFunctionWrapHandler):
        # Calls have no name; omit the key rather than return ``"name": null``.
        data = handler(self)
        if data.get("name") is None:
            data.pop("name", None)
        return data


class EventResponse(BaseModel):
    id: str
    v: int
    org_id: str
    type: str
    ts: str = Field(..., description="ISO 8601 UTC timestamp")
    source: str
    actor: EventActor
    target: Optional[EventResource] = None
    related: list[EventResource] = Field(
        default_factory=list,
        description="Other resources the event concerns, e.g. the call's agent and campaign",
    )
    outcome: Literal["success", "failure"]
    data: dict[str, Any] = Field(default_factory=dict)


class EventListResponse(BaseModel):
    events: list[EventResponse]
    next_cursor: Optional[str] = Field(
        None, description="Pass as `cursor` to fetch the next page; null on the last page"
    )


class EventTypeResponse(BaseModel):
    name: str
    description: str


class CallTranslateResponse(BaseModel):
    """Translated transcript text for one call. Computed on demand, not persisted."""

    translated_text: str
    target_lang: str
