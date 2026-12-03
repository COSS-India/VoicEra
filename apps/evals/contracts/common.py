"""Shared literal types, the base model, and the small models used everywhere."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

SCHEMA_VERSION = "1"
"""Current version of every contract. Bump it on any change after sign-off."""

Layer = Literal["orchestration", "stt", "tts", "llm", "eval", "needs_triage"]
Source = Literal["tester", "scorer", "voicedoctor", "monitor"]
CallKind = Literal["eval", "real"]
"""``eval``: a simulated call placed by the caller. ``real``: a staging or production call."""
Mode = Literal["full", "black_box"]
Verdict = Literal["pass", "fail", "inconclusive"]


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
    """The VoicEra instance and agent a run calls. Stored inside ``Run``, which carries
    the schema version."""

    instance: str
    """Instance name, e.g. ``staging``."""
    ws_url: str
    """``wss://<host>/agent/{org_id}/{agent_id}``; VI: ``wss://<host>/vi/stream``."""
    agent_id: str | None = None
    """Needed when ``ws_url`` does not carry it (VI)."""
    api_base_url: str | None = None
    credential_ref: str | None = None
    """Name of a stored secret (service-user login or CP-11 token), never the value."""
    agent_category: Literal["telephony", "websocket"] | None = None
    provider: str | None = None
    """``vobiz`` | ``plivo`` | ``vi`` | ``go2market``; telephony only."""
    from_number: str | None = None
    """Telephony: caller number sent in the start message and the registration."""
    to_number: str | None = None
    """Telephony: the agent's number (VI uses it to pick the agent)."""


class Evidence(ContractModel):
    """Where in a call a result or finding comes from."""

    t: float | None = None
    """Seconds from call start."""
    turn: int | None = None
    note: str | None = None
