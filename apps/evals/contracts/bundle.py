"""Call artifact bundle: one folder per call, described by its ``manifest.json``.

Stored at ``voicera-evals/{org_id}/{run_id or analysis_id}/{call_id}/`` in MinIO.
The same loader serves eval calls and real calls; files a call does not have are ``None``.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import Field

from apps.evals.contracts.common import SCHEMA_VERSION, CallKind, ContractModel, Mode


class BundleFiles(ContractModel):
    """Paths of the bundle's files, relative to the bundle folder."""

    caller_recording: str | None = None
    """2-channel WAV; eval calls only."""
    caller_log: str | None = None
    """JSONL of caller log events; eval calls only."""
    platform_recording: str | None = None
    """``GET /calls/{id}/recording``; stereo once CP-5 is on."""
    provider_recording: str | None = None
    """``GET /calls/{id}/provider-recording``; the carrier's copy, telephony only."""
    call_metrics: str | None = None
    """``GET /calls/{id}/metrics``, as JSON."""
    transcript: str | None = None
    """``GET /calls/{id}/transcript``."""
    transcript_jsonl: str | None = None
    """``GET /calls/{id}/transcript?format=jsonl``; CP-12, when enabled."""
    call: str | None = None
    """``GET /calls/{id}``, as JSON."""


class CallArtifactBundle(ContractModel):
    """Everything collected for one call: the bundle's ``manifest.json``."""

    schema_version: str = SCHEMA_VERSION
    call_id: str | None
    """The target's CallLog id; ``None`` in black-box runs."""
    kind: CallKind
    instance: str
    mode: Mode
    run_id: str | None = None
    scenario_id: str | None = None
    condition: str | None = None
    repeat: int | None = Field(default=None, ge=1)
    """Repeat number, from 1."""
    files: BundleFiles
    created_at: datetime
