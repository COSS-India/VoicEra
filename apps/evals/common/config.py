"""Config loader: limits, thresholds and the target allow-list, from ``config/*.yaml``.

The numbers live only in the YAML files, so the models have no defaults and a
missing key fails the load.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

import yaml
from pydantic import Field, ValidationError, model_validator

from apps.evals.contracts import ContractModel, Target

CONFIG_DIR = Path(__file__).resolve().parents[1] / "config"

Ratio = Annotated[float, Field(gt=0, le=1)]
PosFloat = Annotated[float, Field(gt=0)]
PosInt = Annotated[int, Field(gt=0)]
PosInts = Annotated[list[PosInt], Field(min_length=1)]
PosFloats = Annotated[list[PosFloat], Field(min_length=1)]
Host = Annotated[str, Field(pattern=r"^[a-z0-9]([a-z0-9.-]*[a-z0-9])?(:[0-9]{1,5})?$")]


class TargetApi(ContractModel):
    """Calls to a target VoicEra API."""

    timeout_s: PosFloat
    retry_delays_s: list[PosFloat]


class Limits(ContractModel):
    """Hard limits on a run (limits.yaml)."""

    max_parallel_calls: PosInt
    max_calls_per_run: PosInt
    max_call_s: PosFloat
    target_api: TargetApi


class Calls(ContractModel):
    """Call thresholds."""

    greeting_timeout_s: PosFloat
    caller_audio_max_wer: Ratio
    farmer_max_turns: PosInt


class Load(ContractModel):
    """Load-test thresholds."""

    levels: PosInts
    rounds_per_level: PosInt
    stop_failed_ratio: Ratio
    pass_failed_ratio: Ratio


class Latency(ContractModel):
    """Latency thresholds."""

    reply_max_s: PosFloat
    reply_p90_max_s: PosFloat
    client_server_gap_max_s: PosFloat
    low_sample_turns: PosInt


class Checks(ContractModel):
    """Thresholds of the individual checks."""

    snr_tolerance_db: PosFloat
    llm_scenario_repeats: PosInt
    judge_runs: PosInt
    cross_check_ratio: Ratio
    tts_wer_margin: Ratio
    slow_number_ratio: PosFloat
    hello_reply_max_s: PosFloat


class Report(ContractModel):
    """Report and review thresholds."""

    retention_days: PosInt
    evidence_max_clicks: PosInt
    too_few_cases: PosInt
    review_ratio: Ratio
    review_min_findings: PosInt


class Calibration(ContractModel):
    """Calibration sizes and pass marks."""

    labelled_calls: PosInt
    double_labelled_calls: PosInt
    inflected_forms_min: PosInt
    parallel_calls: PosInt
    mock_delays_s: PosFloats
    timing_error_max_s: PosFloat
    checker_asr_clips: PosInt
    planted_fault_runs: PosInt
    planted_fault_min_found: PosInt
    reference_runs: PosInt
    stability_runs: PosInt
    stability_max_ratio: Ratio
    wrong_crop_answers: PosInt
    wrong_crop_fail_min: Ratio
    correct_answer_pass_min: Ratio
    attribution_min: Ratio
    high_confidence_right_min: Ratio
    slow_llm_delay_s: PosFloat
    interruption_min_words: PosInt


class Thresholds(ContractModel):
    """Every threshold (thresholds.yaml)."""

    calls: Calls
    load: Load
    latency: Latency
    checks: Checks
    report: Report
    calibration: Calibration


class AllowEntry(ContractModel):
    """One agent evals may call."""

    runtime_host: Host
    api_host: Host
    agent_id: Annotated[str, Field(min_length=1)]
    production: bool

    @property
    def key(self) -> tuple[str, str, str]:
        """What identifies the agent: both hosts and its id."""
        return (self.runtime_host, self.api_host, self.agent_id)


class AllowList(ContractModel):
    """Agents evals may call (allowlist.yaml)."""

    entries: list[AllowEntry]

    @model_validator(mode="after")
    def _no_duplicates(self) -> AllowList:
        # Two entries for one agent could disagree about ``production``.
        keys = [e.key for e in self.entries]
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate allow-list entry")
        return self

    def find(self, target: Target) -> AllowEntry | None:
        """The entry for ``target``, or None when it may not be called."""
        wanted = (
            _netloc(target.runtime_ws_base, "wss", "ws"),
            _netloc(target.api_base_url, "https", "http"),
            target.agent_id,
        )
        return next((e for e in self.entries if e.key == wanted), None)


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


@dataclass(frozen=True)
class EvalConfig:
    """The loaded config and its version."""

    limits: Limits
    thresholds: Thresholds
    allowlist: AllowList
    version: str


class _UniqueKeyLoader(yaml.SafeLoader):
    """SafeLoader that rejects duplicate keys; YAML silently keeps the last one."""

    def construct_mapping(self, node, deep=False):  # type: ignore[no-untyped-def]
        seen = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if key in seen:
                raise yaml.constructor.ConstructorError(
                    None, None, f"duplicate key {key!r}", key_node.start_mark
                )
            seen.add(key)
        return super().construct_mapping(node, deep=deep)


_FILES = (
    ("limits.yaml", Limits),
    ("thresholds.yaml", Thresholds),
    ("allowlist.yaml", AllowList),
)


def load_config(config_dir: Path = CONFIG_DIR) -> EvalConfig:
    """Load and validate the three files. Raises ``ValueError`` naming the bad file.

    ``version`` is a SHA-256 over the files' names and exact bytes, so any change,
    comments included, gives a new version.
    """
    digest = hashlib.sha256()
    models = []
    for name, model in _FILES:
        raw = (config_dir / name).read_bytes()
        # Length prefixes keep the file boundaries unambiguous.
        encoded = name.encode()
        for part in (encoded, raw):
            digest.update(len(part).to_bytes(8, "big") + part)
        try:
            models.append(model.model_validate(yaml.load(raw, Loader=_UniqueKeyLoader)))
        except (yaml.YAMLError, ValidationError) as exc:
            raise ValueError(f"{name}: {exc}") from exc
    return EvalConfig(*models, version=digest.hexdigest())


def code_version() -> str:
    """``GIT_SHA`` if set, else the full commit id of this checkout (``-dirty`` if edited)."""
    sha = os.environ.get("GIT_SHA")
    if sha:
        return sha
    try:
        out = subprocess.run(
            ["git", "describe", "--always", "--dirty", "--abbrev=40", "--exclude=*"],
            cwd=Path(__file__).resolve().parent,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        out = ""
    if not out:
        raise RuntimeError("Cannot find the code version (X-R22): set GIT_SHA")
    return out


def run_versions(config: EvalConfig) -> dict[str, str]:
    """The code and config versions, for ``Run.versions``."""
    return {"code": code_version(), "config": config.version}
