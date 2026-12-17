"""Config loader: limits, thresholds and the target allow-list, from ``config/*.yaml``.

The numbers live only in the YAML files, so the models have no defaults and a
missing key fails the load.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

import yaml
from pydantic import Field, ValidationError

from apps.evals.contracts import ContractModel

CONFIG_DIR = Path(__file__).resolve().parents[1] / "config"

Ratio = Annotated[float, Field(gt=0, le=1)]
PosFloat = Annotated[float, Field(gt=0)]
PosInt = Annotated[int, Field(gt=0)]
PosInts = Annotated[list[PosInt], Field(min_length=1)]
PosFloats = Annotated[list[PosFloat], Field(min_length=1)]


class Limits(ContractModel):
    """Hard limits on a run (limits.yaml)."""

    max_parallel_calls: PosInt
    max_calls_per_run: PosInt
    max_call_s: PosFloat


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


@dataclass(frozen=True)
class EvalConfig:
    """The loaded config and its version."""

    limits: Limits
    thresholds: Thresholds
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
