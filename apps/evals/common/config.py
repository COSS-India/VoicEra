"""Config loader: limits, thresholds and the owner's target allow-list, from ``config/*.yaml``.

The numbers live only in the YAML files, so the models have no defaults and a
missing key fails the load. The allow-list entries are the targets themselves.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import Field, ValidationError, model_validator

from apps.evals.contracts import ContractModel, Target
from apps.evals.contracts.common import _netloc

CONFIG_DIR = Path(__file__).resolve().parents[1] / "config"

Ratio = Annotated[float, Field(gt=0, le=1)]
PosFloat = Annotated[float, Field(gt=0)]
PosInt = Annotated[int, Field(gt=0)]
PosInts = Annotated[list[PosInt], Field(min_length=1)]
PosFloats = Annotated[list[PosFloat], Field(min_length=1)]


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
    simulated_max_turns: PosInt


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
    wrong_subject_answers: PosInt
    wrong_subject_fail_min: Ratio
    correct_answer_pass_min: Ratio
    attribution_min: Ratio
    high_confidence_right_min: Ratio
    slow_llm_delay_s: PosFloat
    interruption_min_words: PosInt


class CallerSettings(ContractModel):
    """How the scripted caller listens and takes turns."""

    bot_stop_gap_s: float = Field(
        ge=0.2, le=5.0, title="Silence before taking a turn (s)"
    )
    """Quiet time after the agent stops speaking before the caller takes its turn."""

    follow_bot_messages: bool = Field(title="Follow the agent's speaking messages")
    """Whether to use the agent's started/stopped speaking messages to take turns."""

    use_turn_model: bool = Field(title="Ask the turn model when there are no messages")
    """Whether to ask the turn model when the agent sends no speaking messages."""

    turn_check_after_s: float = Field(
        ge=0.2, le=2.0, title="Silence before asking the turn model (s)"
    )
    """Quiet time after agent speech before asking the turn model."""

    give_up_interrupting_s: float = Field(
        ge=1.0, le=60.0, title="Silence before giving up a planned interruption (s)"
    )
    """Quiet time after a too-short answer before a line planned to start during it is given up."""

    bot_speech_confidence: float = Field(
        ge=0.1, le=1.0, title="Speech detector confidence"
    )
    """Minimum voice-detector confidence required to count audio as agent speech."""

    bot_min_speech_s: float = Field(
        ge=0.0, le=1.0, title="Shortest sound that counts as speech (s)"
    )
    """Minimum consecutive speech duration required to count audio as an utterance."""

    wait_for_last_answer: bool = Field(title="Wait for the answer to the last line")
    """Whether to wait for the agent to finish answering the final scripted line."""

    hello_after_silence_s: float = Field(
        ge=0.5, le=60.0, title="Silence before saying hello (s)"
    )
    """Quiet time before a hello-after-silence turn speaks."""

    hello_text: str = Field(min_length=1, pattern=r"\S", title="Default hello text")
    """Default line spoken for a hello-after-silence turn without audio or text."""

    tts_model: str = Field(min_length=1, pattern=r"\S", title="TTS model")
    """Sarvam voice model used to speak scripted text turns."""

    tts_voice: str = Field(min_length=1, pattern=r"\S", title="TTS voice")
    """Sarvam speaker voice used to speak scripted text turns."""


class SimulatedCallerSettings(ContractModel):
    """How the simulated caller transcribes and decides what to say."""

    stt_model: str = Field(min_length=1, pattern=r"\S", title="STT model")
    """Sarvam speech-to-text model used to transcribe agent speech."""

    llm_provider: Literal["openai", "openrouter"] = Field(
        title="Caller LLM provider"
    )
    """Provider used to run the simulated caller's LLM."""

    llm_model: str = Field(min_length=1, pattern=r"\S", title="Caller LLM model")
    """Model name sent to the caller LLM provider."""

    llm_reasoning_effort: str | None = Field(title="Caller LLM reasoning effort")
    """Reasoning effort sent to the caller LLM, or null to omit."""

    llm_temperature: float = Field(
        ge=0.0, le=2.0, title="Caller LLM temperature"
    )
    """Sampling temperature used for the caller LLM."""

    no_answer_s: float = Field(
        ge=3.0, le=60.0, title="Silence before treating turn as no answer (s)"
    )
    """Quiet time before telling the caller LLM that the agent stayed silent."""


class Thresholds(ContractModel):
    """Every threshold (thresholds.yaml)."""

    calls: Calls
    caller: CallerSettings
    simulated_caller: SimulatedCallerSettings
    load: Load
    latency: Latency
    checks: Checks
    report: Report
    calibration: Calibration


class AllowList(ContractModel):
    """Targets evals may call (allowlist.yaml)."""

    entries: list[Target]

    @model_validator(mode="after")
    def _no_duplicates(self) -> AllowList:
        # Two entries for the same target or agent could disagree about production.
        seen_ids: set[str] = set()
        seen_agents: set[tuple[str | None, str | None, str]] = set()
        for entry in self.entries:
            if entry.target_id in seen_ids:
                raise ValueError(f"duplicate target_id {entry.target_id!r}")
            seen_ids.add(entry.target_id)
            key = (
                _netloc(entry.runtime_ws_base, "wss", "ws"),
                _netloc(entry.api_base_url, "https", "http"),
                entry.agent_id,
            )
            if key in seen_agents:
                raise ValueError(
                    f"duplicate allow-list entry for agent {entry.agent_id!r}"
                )
            seen_agents.add(key)
        return self

    def find(self, target_id: str) -> Target | None:
        """The target for ``target_id``, or None when it may not be called."""
        return next((e for e in self.entries if e.target_id == target_id), None)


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
