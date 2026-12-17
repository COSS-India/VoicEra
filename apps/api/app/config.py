"""Application settings loaded from environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_ROOT_DIR = Path(__file__).resolve().parent.parent.parent.parent
_ENV_FILE = _ROOT_DIR / ".env"


class Settings(BaseSettings):
    """Runtime configuration for the Voicera API."""

    model_config = SettingsConfigDict(
        env_file=str(_ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Mongo-compatible DB (FerretDB wire protocol)
    MONGODB_HOST: str = "localhost"
    MONGODB_PORT: int = 27017
    MONGODB_USER: str = "admin"
    # No default: a publicly known password is worse than a failed login.
    MONGODB_PASSWORD: str = ""
    MONGODB_DATABASE: str = "voicera"
    # FerretDB uses PostgreSQL users (SCRAM-SHA-256). Leave authSource empty.
    MONGODB_AUTH_SOURCE: str = ""
    MONGODB_AUTH_MECHANISM: str = ""

    API_V1_PREFIX: str = "/api/v1"
    PROJECT_NAME: str = "Voicera API"
    VERSION: str = "0.1.0"
    DEBUG: bool = False

    SECRET_KEY: str = Field(
        default="",
        description="JWT signing key; required in production",
    )
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 120
    JWT_ALGORITHM: str = "HS256"

    # Email. Settings every provider shares use EMAIL_*; each adapter reads its own
    # prefixed settings (app/services/mail). The old MAILTRAP_FROM_* names still work.
    EMAIL_PROVIDER: str = Field(default="mailtrap", description="mailtrap, ses, or none to turn email off")
    EMAIL_FROM_ADDRESS: str = Field(
        default="",
        validation_alias=AliasChoices("EMAIL_FROM_ADDRESS", "MAILTRAP_FROM_EMAIL"),
        description="Sender address, on a domain the provider has verified",
    )
    EMAIL_FROM_NAME: str = Field(
        default="VoicEra",
        validation_alias=AliasChoices("EMAIL_FROM_NAME", "MAILTRAP_FROM_NAME"),
    )
    EMAIL_REPLY_TO: str = ""
    MAILTRAP_API_TOKEN: str = ""
    MAILTRAP_SANDBOX_ID: str = Field(default="", description="Deliver to this Mailtrap testing inbox instead")
    SES_REGION: str = ""
    SES_CONFIGURATION_SET: str = ""
    EMAIL_VERIFICATION_REQUIRED: bool = Field(
        default=False, description="Sign-up needs a code emailed to the address before the account exists"
    )
    FRONTEND_URL: str = "http://localhost:3000"

    INTERNAL_API_KEY: str = ""
    PROVIDER_AUTH_ENCRYPTION_KEY: str = Field(
        default="",
        description="Fernet key for encrypting ProviderAuth credential blobs",
    )

    # --- VoicEra Secure (contact vault) -----------------------------------
    SECURE_VAULT_KEYS: str = Field(
        default="",
        description=(
            "Comma-separated versioned AES-256 keys for the contact vault, "
            "'v1:<urlsafe-base64 32 bytes>,v2:<...>'. Required for any vault "
            "operation; there is no fallback cipher."
        ),
    )
    SECURE_VAULT_ACTIVE_KEY_VERSION: str = Field(
        default="",
        description="Key version used for new encryptions (must exist in SECURE_VAULT_KEYS)",
    )
    SECURE_VAULT_INDEX_KEY: str = Field(
        default="",
        description=(
            "Separate urlsafe-base64 32-byte HMAC key for the duplicate-detection "
            "blind index. Must differ from every data key."
        ),
    )
    SECURE_SERVICE_CREDENTIALS: str = Field(
        default="",
        description=(
            "Service identities allowed to call the resolve API, comma-separated "
            "'service_id|scope+scope|secret'. Separate from INTERNAL_API_KEY."
        ),
    )
    SECURE_DEFAULT_REGION: str = Field(
        default="IN",
        description="Region used to parse contact numbers written without a '+' prefix",
    )
    SECURE_RESOLVE_RATE_LIMIT_PER_MINUTE: int = Field(
        default=600,
        description="Max contact resolutions per service identity per organisation per minute",
    )
    SECURE_DENIAL_ALERT_THRESHOLD: int = Field(
        default=5,
        description="Denied resolutions by one actor within 5 minutes that raise a suspicious_access event",
    )
    SECURE_CONTACT_RETENTION_DAYS: int = Field(
        default=365,
        description="Days a deleted-or-inactive vault record keeps its ciphertext before purge",
    )
    SECURE_ENFORCE_VAULT_CAMPAIGNS: bool = Field(
        default=False,
        description="When true, new campaigns must use source_type='secure_contacts'",
    )
    PLATFORM_ADMIN_EMAILS: str = Field(
        default="",
        description=(
            "Comma-separated emails of VoicEra platform admins (manage adopters; no "
            "access to an adopter's data unless also a member of it)"
        ),
    )
    TELEPHONY_MOCK_ENABLED: bool = Field(
        default=False,
        description="Register the mock telephony provider (local demos and tests only)",
    )

    CHROMA_BASE_DIR: str = Field(
        default="app/rag/chroma_data",
        description="Root directory for per-org Chroma knowledge stores",
    )
    KB_EMBEDDING_API_KEY: str = Field(
        default="",
        description="OpenAI API key for knowledge-base embeddings (temporary global key)",
    )
    KB_EMBEDDING_MODEL: str = Field(
        default="text-embedding-3-small",
        description="Embedding model for knowledge-base ingest and retrieval",
    )
    KB_MAX_UPLOAD_BYTES: int = Field(
        default=25 * 1024 * 1024,
        description="Maximum PDF upload size for knowledge base",
    )
    S3_BUCKET: str = Field(
        default="",
        description="S3 bucket for call artifacts, campaign CSVs and KB PDFs",
    )
    MINIO_BUCKET: str = Field(
        default="",
        description="Legacy name for S3_BUCKET, read when S3_BUCKET is unset",
    )

    @property
    def storage_bucket(self) -> str:
        """Effective bucket: S3_BUCKET, then MINIO_BUCKET, then the dev default."""
        return (self.S3_BUCKET or self.MINIO_BUCKET or "voicera-local-dev").strip()
    VOICE_SERVER_BASE_URL: str = Field(
        default="",
        description=(
            "Public base URL of the voice server for telephony answer/hangup webhooks "
            "(e.g. https://voice.example.com)"
        ),
    )

    REDIS_URL: str = Field(
        default="redis://localhost:6379",
        description="Redis URL for ARQ job queue and campaign pub/sub",
    )
    DEFAULT_ORG_CONCURRENCY_LIMIT: int = Field(
        default=10,
        description="Default max concurrent calls per organisation",
    )
    TRANSLATE_RATE_LIMIT_PER_MIN: int = Field(
        default=20,
        description="Max uncached transcript translations per organisation per minute",
    )
    CAMPAIGN_BATCH_SIZE: int = Field(
        default=10,
        description="Default queued runs processed per campaign batch",
    )
    CAMPAIGN_MAX_CSV_BYTES: int = Field(
        default=5 * 1024 * 1024,
        description="Maximum campaign CSV upload size",
    )
    ENABLE_CAMPAIGN_ORCHESTRATOR: bool = Field(
        default=True,
        description="When true, API startup can spawn orchestrator (docker uses separate service)",
    )

    COPILOT_LLM_PROVIDER: str = Field(
        default="openai",
        description=(
            "Provider id used for Copilot chat completions. Supported today: "
            "'openai', 'groq' (free tier), 'openrouter' — all OpenAI-compatible "
            "chat-completions APIs. See apps/api/app/services/copilot/engine.py."
        ),
    )
    COPILOT_LLM_MODEL: str = Field(
        default="",
        description=(
            "Chat-completions model used by the Copilot. Leave unset to use "
            "COPILOT_LLM_PROVIDER's own default model from the provider registry "
            "(apps/providers/cloud/<provider>/catalog.py)."
        ),
    )
    COPILOT_LLM_API_KEY: str = Field(
        default="",
        description=(
            "Fallback API key for COPILOT_LLM_PROVIDER when the organisation has no "
            "stored ProviderAuth credential for it. For provider='openai' only, also "
            "falls back to KB_EMBEDDING_API_KEY if unset (both are OpenAI keys in a "
            "typical local setup)."
        ),
    )
    COPILOT_MAX_TOOL_ITERATIONS: int = Field(
        default=4,
        description="Max sequential tool-call rounds per Copilot turn, to bound runaway loops",
    )
    COPILOT_MAX_OUTPUT_TOKENS: int = Field(
        default=512,
        description=(
            "max_tokens passed to every Copilot chat-completions call, bounding "
            "worst-case generation length and cost. Lowered from 1024: on a "
            "provider with a tight TPM cap (this account's real Groq limit is "
            "8000/min, confirmed via its own rate-limit headers), max_tokens is "
            "reserved against that budget whether or not the response uses it "
            "all, so every unclaimed token here is real headroom lost on every "
            "single call. Every real response observed in this chat panel "
            "(compact by design — see the system prompt's formatting guidance) "
            "comfortably fits well under 512. Most of a turn's cost is still "
            "the system prompt + tool schemas (input, not output) — see "
            "SYSTEM_PROMPT_TEMPLATE / TOOL_SPECS for that side of the budget."
        ),
    )
    COPILOT_REASONING_EFFORT: str = Field(
        default="low",
        description=(
            "Reasoning effort for gpt-oss models (low, medium, high; blank = the provider's "
            "default). Their reasoning counts against COPILOT_MAX_OUTPUT_TOKENS, and at the "
            "default effort it can use the whole budget and leave no answer."
        ),
    )
    COPILOT_HISTORY_MESSAGES: int = Field(
        default=16,
        description="Max prior messages (from the stored conversation) replayed as context",
    )
    COPILOT_ATTACHMENT_MAX_BYTES: int = Field(
        default=8 * 1024 * 1024,
        description="Maximum image size a user can attach to a Copilot message",
    )
    COPILOT_DOCUMENT_MAX_BYTES: int = Field(
        default=20 * 1024 * 1024,
        description="Maximum size of a document (PDF, Word, PowerPoint, Excel, text) attached to a Copilot message",
    )
    COPILOT_DOCUMENT_CONTEXT_CHARS: int = Field(
        default=6000,
        description=(
            "How much of the chat's attached documents is sent with each turn, in characters "
            "(about 4 per token in English, fewer in Indic scripts). A longer document is cut "
            "to the parts that best match the question. Kept small for Groq's 8000 tokens/min "
            "cap; raise it on a provider with more headroom."
        ),
    )
    COPILOT_DOCUMENTS_PER_CHAT: int = Field(
        default=5,
        description="How many of a chat's most recent documents stay in context on later turns",
    )
    COPILOT_VISION_MODEL: str = Field(
        default="",
        description=(
            "Model that reads attached images when the Copilot's own model can't. Blank = "
            "a default for COPILOT_LLM_PROVIDER (see _VISION_DEFAULT_MODELS in "
            "apps/api/app/services/copilot/engine.py)."
        ),
    )

    # Platform default providers (see auth_service "platform default providers").
    DEFAULT_PROVIDERS_ORG_ID: str = Field(
        default="",
        description=(
            "Workspace whose Integrations keys are lent to every workspace that hasn't "
            "connected its own. Blank = off."
        ),
    )
    DEFAULT_PROVIDERS: str = Field(
        default="",
        description="Comma-separated AI providers to lend, e.g. openai,sarvam (not telephony).",
    )

    # Public "try an agent" preview (no sign-up). See app/services/try_agent.py.
    TRY_ENABLED: bool = Field(default=True, description="Serve the public /try preview endpoints")
    TRY_LLM_PROVIDER: str = Field(
        default="openai",
        description=(
            "AI model for the preview's calls, in order of preference (comma-separated): openai, groq, "
            "openrouter or openai_compatible (a server connected under Integrations with its own base URL, "
            "e.g. Gemma; list it in DEFAULT_PROVIDERS too). The builder's own text (prompts, greetings, "
            "translations) uses the same order. E.g. 'openai_compatible,openai' falls back to OpenAI when the "
            "server isn't set up."
        ),
    )
    TRY_LLM_MODEL: str = Field(default="", description="Blank = gpt-4.1 on OpenAI (the demo spec's model)")
    TRY_LLM_API_KEY: str = Field(
        default="",
        description=(
            "Platform key for the preview. Blank = KB_EMBEDDING_API_KEY for OpenAI, or "
            "COPILOT_LLM_API_KEY when TRY_LLM_PROVIDER matches COPILOT_LLM_PROVIDER."
        ),
    )
    TRY_KEY_ORG_ID: str = Field(
        default="",
        description=(
            "Use this organisation's Integrations key for TRY_LLM_PROVIDER when "
            "TRY_LLM_API_KEY is blank (e.g. the platform team's own workspace)."
        ),
    )
    TRY_TURNS_PER_IP_HOUR: int = Field(
        default=0, description="Preview text requests (greeting, transcript lines, summary) per visitor IP per hour; 0 = no limit"
    )
    TRY_TURNS_PER_DAY: int = Field(default=0, description="Preview text requests across all visitors per day; 0 = no limit")
    TRY_CALLS_PER_IP_HOUR: int = Field(default=0, description="Preview test calls per visitor IP per hour; 0 = no limit")
    TRY_CALLS_PER_DAY: int = Field(default=0, description="Preview test calls across all visitors per day; 0 = no limit")
    TRY_CALL_MAX_SECONDS: int = Field(default=180, description="The browser ends a preview test call after this long")
    TRY_AGENT_TTL_MINUTES: int = Field(default=30, description="Preview agents are deleted after this long")
    TRY_STT_PROVIDERS: str = Field(
        # IndicConformer (the spec's listener) has no English; Indic-Transcribe or
        # Indic Nemotron on the same model server take English, then cloud keys.
        default="indic_conformer,indic_transcribe,indic_nemotron,sarvam,google,openai",
        description="Speech recognition for preview calls, in order of preference (first available wins)",
    )
    TRY_TTS_PROVIDERS: str = Field(
        default="maya2_native,indic_orpheus,sarvam,google,openai",
        description="Voice for preview calls, in order of preference (first available wins)",
    )
    DEMO_KB_STATES: str = Field(
        default="National,KA,State,District",
        description=(
            "Knowledge-base 'state' values the demo loads (scope gate). The workbook is written for "
            "Karnataka, so its State and District rows are Karnataka rows."
        ),
    )
    TRY_TRUSTED_PROXY_HOPS: int = Field(
        default=1,
        description=(
            "Proxies in front of the API that append X-Forwarded-For (the Next.js server is one; "
            "add one for nginx or a load balancer). 0 = use the socket address."
        ),
    )
    # Phone test calls from the Package Builder: VoicEra's own telephony account
    # calls the visitor's phone. Blank provider = phone calls off (browser only).
    TRY_PHONE_PROVIDER: str = Field(default="", description="plivo, vobiz or mock (local only); blank = off")
    TRY_PHONE_AUTH_ID: str = Field(default="", description="Auth ID of VoicEra's own telephony account")
    TRY_PHONE_AUTH_TOKEN: str = Field(default="", description="Auth token of VoicEra's own telephony account")
    TRY_PHONE_NUMBER: str = Field(
        default="", description="Caller ID for phone test calls before sign-in (used by the public builder only)"
    )
    SANDBOX_PHONE_NUMBER: str = Field(
        default="", description="Caller ID for phone test calls after sign-in (the Package Builder in the sandbox)"
    )
    TRY_FREE_PHONE_CALLS: int = Field(
        default=1,
        description=(
            "Answered phone test calls a visitor gets before signing up, for life: per visitor (browser) "
            "and per phone number. 0 = no phone calls before sign-up"
        ),
    )
    TRY_PHONE_CALLS_PER_IP: int = Field(
        default=3, description="Answered free phone test calls per network (IP), for life; 0 = no network cap"
    )
    TRY_PHONE_FAILED_PER_DAY: int = Field(
        default=3,
        description="Phone dials that don't connect (no answer, busy, failed) per visitor per India day; 0 = no cap",
    )
    # Visitor allowances on the public builder (signed-out only; see app/services/try_allowance.py).
    TRY_BROWSER_TRIES: int = Field(
        default=4, description="Browser test agents per visitor before a cooldown; 0 = no limit"
    )
    TRY_BROWSER_TRIES_PER_IP: int = Field(
        default=12, description="Browser test agents per network (IP) before the same cooldown; 0 = no network cap"
    )
    TRY_BROWSER_RESET_HOURS: int = Field(
        default=24, description="Hours from the last allowed browser try until the count starts again at 0"
    )
    TRY_DRAFT_DAYS: int = Field(
        default=30, description="Days a signed-out visitor's agents are kept to carry into a new account"
    )

    # Sandbox usage limits (sandbox.voicera.world). See app/services/sandbox_limits.py.
    SANDBOX_LIMITS_ENABLED: bool = Field(default=True, description="Hold every workspace to the sandbox limits below")
    SANDBOX_ORGS_PER_IP: int = Field(default=2, description="Organisations one IP address can create; 0 = no limit")
    SANDBOX_INVITES_PER_ORG_PER_DAY: int = Field(
        default=20, description="Invitations one organisation can create in 24 hours; 0 = no limit"
    )
    SANDBOX_TEST_MINUTES_PER_DAY: int = Field(
        default=180, description="Browser (web) test call minutes per organisation per day; 0 = no limit"
    )
    SANDBOX_PHONE_MINUTES_PER_DAY: int = Field(
        default=60, description="Phone (telephony) call minutes per organisation per day, separate from browser minutes; 0 = no limit"
    )
    SANDBOX_CONCURRENT_CALLS: int = Field(
        default=5, description="Simultaneous calls per organisation in the sandbox; 0 = no limit"
    )
    SANDBOX_MAX_CALL_SECONDS: int = Field(
        default=180, description="Every sandbox call ends after this many seconds; 0 = no limit"
    )
    SANDBOX_CAMPAIGN_MAX_ROWS: int = Field(
        default=10, description="Numbers one sandbox campaign can call; 0 = no limit"
    )
    SANDBOX_ACTIVE_CAMPAIGNS: int = Field(
        default=1, description="Campaigns running (or paused by the daily limit) at once per organisation; 0 = no limit"
    )
    # Shared sandbox telephony: sandbox organisations with no telephony of their
    # own call from VoicEra's account (TRY_PHONE_*) and SANDBOX_PHONE_NUMBER.
    # Call length is SANDBOX_MAX_CALL_SECONDS and daily phone time
    # SANDBOX_PHONE_MINUTES_PER_DAY; see docs/developer/reference/shared-telephony.md.
    SANDBOX_RING_TIMEOUT_SECONDS: int = Field(
        default=20, description="Shared-number calls stop ringing after this many seconds"
    )
    SANDBOX_TELEPHONY_MAX_CONCURRENT: int = Field(
        default=40, description="Shared-number calls at once across the whole sandbox"
    )
    SANDBOX_ORG_PHONE_CONCURRENCY: int = Field(
        default=6, description="Shared-number calls at once per organisation"
    )
    SANDBOX_CAMPAIGN_POOL: int = Field(
        default=30, description="Of SANDBOX_TELEPHONY_MAX_CONCURRENT, the most campaigns may hold at once"
    )
    SANDBOX_CAMPAIGN_MAX_PER: int = Field(
        default=5, description="Lines one shared-number campaign may hold (its fair share is at most this)"
    )
    SANDBOX_PHONE_LOCK_SECONDS: int = Field(
        default=240, description="How long a phone is held as 'already being called' if its call never reports an end"
    )
    SANDBOX_DAY_UTC_OFFSET_MINUTES: int = Field(
        default=330, description="The sandbox day starts at midnight at this offset from UTC (330 = India)"
    )
    SANDBOX_KB_TEXT_PDF_ONLY: bool = Field(
        default=True,
        description="Knowledge base: refuse PDFs with no text layer (scanned or image-only) and PDFs not in English",
    )

    EVENTLOG_RETENTION_DAYS: int = Field(
        default=365,
        ge=365,
        description="Days to keep audit events (minimum 365)",
    )
    EVENTLOG_WRITE_TIMEOUT_MS: int = Field(
        default=500,
        gt=0,
        description="Upper bound on one audit event write before falling back to stdout",
    )
    EVENTLOG_EXPORT_MAX_ROWS: int = Field(
        default=100_000,
        gt=0,
        description="Maximum rows in one audit log CSV export",
    )

    TTS_PREVIEW_MAX_CHARS: int = Field(
        default=300,
        description="Maximum characters accepted in a voice preview request",
    )
    TTS_PREVIEW_RATE_LIMIT_PER_MINUTE: int = Field(
        default=20,
        description="Voice previews allowed per organisation per minute",
    )
    TTS_PREVIEW_TIMEOUT_S: float = Field(
        default=15.0,
        description="Timeout for a single voice preview provider call",
    )
    TTS_PREVIEW_BUCKET: str = Field(
        default="voicera-tts-preview",
        description="Dedicated S3 bucket for cached voice preview audio",
    )

    @field_validator(
        "DEBUG",
        "SECURE_ENFORCE_VAULT_CAMPAIGNS",
        "TELEPHONY_MOCK_ENABLED",
        "SANDBOX_LIMITS_ENABLED",
        "SANDBOX_KB_TEXT_PDF_ONLY",
        mode="before",
    )
    @classmethod
    def coerce_debug(cls, value: Any) -> bool:
        """Accept common truthy strings; treat anything else as False.

        Host shells often export DEBUG=release / production, which must not
        crash settings parsing.
        """
        if isinstance(value, bool):
            return value
        if value is None:
            return False
        if isinstance(value, (int, float)):
            return bool(value)
        if isinstance(value, str):
            return value.strip().lower() in {"1", "true", "yes", "on"}
        return False

    @property
    def mongodb_uri(self) -> str:
        """Build Mongo-compatible connection URI (FerretDB or MongoDB).

        Omits the "{user}:{pass}@" segment entirely when both are blank —
        a no-auth local mongod (a common bare-metal local-dev setup) has no
        such user, and newer pymongo versions reject an empty-string
        username outright ("The empty string is not valid username") rather
        than treating it as anonymous, so a literal empty segment is a hard
        connection failure, not just an ignored no-op.
        """
        auth = f"{self.MONGODB_USER}:{self.MONGODB_PASSWORD}@" if self.MONGODB_USER or self.MONGODB_PASSWORD else ""
        uri = f"mongodb://{auth}{self.MONGODB_HOST}:{self.MONGODB_PORT}/{self.MONGODB_DATABASE}"
        params: list[str] = []
        if self.MONGODB_AUTH_SOURCE:
            params.append(f"authSource={self.MONGODB_AUTH_SOURCE}")
        if self.MONGODB_AUTH_MECHANISM:
            params.append(f"authMechanism={self.MONGODB_AUTH_MECHANISM}")
        if params:
            return f"{uri}?{'&'.join(params)}"
        return uri


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
