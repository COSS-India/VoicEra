"""Shared literal types, the base model, and the small models used everywhere."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

SCHEMA_VERSION = "1"
"""Current version of every contract. Bump it on any change after sign-off."""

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
    """The VoicEra agent a run calls. Stored inside ``Run``, which carries the schema
    version."""

    target_id: str
    label: str
    runtime_ws_base: str
    """``wss://{runtime}``."""
    api_base_url: str
    """API host without ``/api/v1``, e.g. ``https://api.example.com``."""
    org_id: str
    agent_id: str
    token_ref: str
    """Name of a VoicEra provider-auth entry, never the token itself (X-R19)."""
    allow_production: bool = False
