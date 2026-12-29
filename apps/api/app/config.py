"""Application settings loaded from environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import Field, field_validator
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

    MAILTRAP_API_TOKEN: str = ""
    MAILTRAP_FROM_EMAIL: str = "noreply@voicera.com"
    MAILTRAP_FROM_NAME: str = "Voicera"
    FRONTEND_URL: str = "http://localhost:3000"

    INTERNAL_API_KEY: str = ""
    PROVIDER_AUTH_ENCRYPTION_KEY: str = Field(
        default="",
        description="Fernet key for encrypting ProviderAuth credential blobs",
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
    # Shared provider keys (see auth_service, "shared provider keys").
    DEFAULT_PROVIDERS_ORG_ID: str = Field(
        default="",
        description=(
            "Organisation whose Integrations keys are shared with every organisation "
            "that has none of its own. Blank = off."
        ),
    )
    DEFAULT_PROVIDERS: str = Field(
        default="",
        description="Comma-separated speech/LLM providers to share, e.g. bodhan (never telephony).",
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
        default=25 * 1024 * 1024,
        description="Maximum campaign CSV upload size",
    )
    CAMPAIGN_SYNC_JOB_TIMEOUT: int = Field(
        default=1800,
        ge=60,
        description="ARQ timeout in seconds for campaign CSV/source sync",
    )
    CAMPAIGN_BATCH_JOB_TIMEOUT: int = Field(
        default=900,
        ge=60,
        description="ARQ timeout in seconds for one campaign dispatch batch",
    )
    CAMPAIGN_BATCH_STALE_SECONDS: int = Field(
        default=960,
        ge=60,
        description="Seconds before the orchestrator treats a batch as stale",
    )
    ENABLE_CAMPAIGN_ORCHESTRATOR: bool = Field(
        default=True,
        description="When true, API startup can spawn orchestrator (docker uses separate service)",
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
    @field_validator("DEBUG", mode="before")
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
        """Build Mongo-compatible connection URI (FerretDB or MongoDB)."""
        uri = (
            f"mongodb://{self.MONGODB_USER}:{self.MONGODB_PASSWORD}"
            f"@{self.MONGODB_HOST}:{self.MONGODB_PORT}/{self.MONGODB_DATABASE}"
        )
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
