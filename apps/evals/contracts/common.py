"""Shared literal types, the base model, and the small models used everywhere."""

from __future__ import annotations

import re
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

SCHEMA_VERSION = "1"
"""Current version of every contract. Bump it on any change after sign-off."""

HOST_PATTERN = r"^[a-z0-9]([a-z0-9.-]*[a-z0-9])?(:[0-9]{1,5})?$"
_HOST_RE = re.compile(HOST_PATTERN)
TARGET_ID_PATTERN = r"^[a-z0-9][a-z0-9_-]{0,39}$"


def _netloc(url: str, secure: str, plain: str) -> str | None:
    """Lower-cased netloc of ``url`` if its scheme is allowed, else None.

    The whole netloc is compared, so the port and any userinfo count:
    ``good.example.com@evil.example.org`` is host ``evil.example.org`` and never
    matches ``good.example.com``. The plain scheme is accepted only for the local mock.
    """
    try:
        parts = urlsplit(url)
        local = parts.hostname in ("localhost", "127.0.0.1")
    except ValueError:
        return None
    schemes = (secure, plain) if local else (secure,)
    return parts.netloc.lower() if parts.scheme in schemes else None


def token_ref_for(target_id: str) -> str:
    """Provider-auth entry name for one target's bearer token."""
    return f"voicera_target.{target_id}"

Layer = Literal[
    "asr", "llm", "tts", "orchestrator", "unknown", "unknown_audio", "unknown_no_stage"
]
CallerMode = Literal["scripted", "simulated_farmer"]
ConditionTag = Literal[
    "clean", "background_noise", "low_voice", "whisper", "talk_over", "other"
]
Severity = Literal["fatal", "major", "minor"]


class ContractModel(BaseModel):
    """Base for every contract model.

    Unknown fields are rejected, so typos fail loudly. NaN and infinity are rejected:
    JSON has no NaN, so it would be written as ``null`` and read back as "not
    available". Field docstrings become descriptions in the exported JSON Schema.
    """

    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, use_attribute_docstrings=True
    )


class Target(ContractModel):
    """An agent evals may call. Written only by the owner in config/allowlist.yaml; a Run keeps a frozen copy."""

    target_id: Annotated[str, Field(pattern=TARGET_ID_PATTERN)]
    label: str
    runtime_ws_base: str
    """``wss://{runtime}``."""
    api_base_url: str
    """API host without ``/api/v1``, e.g. ``https://api.example.com``."""
    org_id: str
    agent_id: str
    production: bool

    @field_validator("runtime_ws_base")
    @classmethod
    def _check_runtime_ws_base(cls, v: str) -> str:
        netloc = _netloc(v, "wss", "ws")
        if netloc is None or not _HOST_RE.fullmatch(netloc):
            raise ValueError("runtime_ws_base must be wss://host (ws only for localhost)")
        return v

    @field_validator("api_base_url")
    @classmethod
    def _check_api_base_url(cls, v: str) -> str:
        netloc = _netloc(v, "https", "http")
        if netloc is None or not _HOST_RE.fullmatch(netloc):
            raise ValueError("api_base_url must be https://host (http only for localhost)")
        return v

    @property
    def token_ref(self) -> str:
        """Name of a VoicEra provider-auth entry, never the token itself (X-R19)."""
        return token_ref_for(self.target_id)
