"""Every contract has a committed sample that validates and survives a JSON round trip."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import BaseModel

from apps.evals.contracts import (
    SCHEMA_VERSION,
    Finding,
    FrameLogLine,
    JudgeVerdict,
    Rubric,
    RuleResult,
    Run,
    Scenario,
    Target,
    TestCall,
    TurnTrace,
    WordTime,
)
from apps.evals.contracts.export import SCHEMAS

SAMPLES = Path(__file__).resolve().parents[2] / "fixtures" / "contracts"

MODEL_SAMPLES: dict[str, type[BaseModel]] = {
    "target.json": Target,
    "run.json": Run,
    "scenario.yaml": Scenario,
    "scenario_simulated.yaml": Scenario,
    "scenario_simulated_bank.yaml": Scenario,
    "test_call.json": TestCall,
    "turn_trace.json": TurnTrace,
    "rule_result.json": RuleResult,
    "word_time.json": WordTime,
    "rubric.json": Rubric,
    "judge_verdict.json": JudgeVerdict,
    "finding.json": Finding,
}

VERSIONED = [
    Run,
    Scenario,
    TestCall,
    TurnTrace,
    RuleResult,
    Rubric,
    JudgeVerdict,
    Finding,
]
UNVERSIONED = [Target, FrameLogLine, WordTime]


def _load(name: str) -> Any:
    text = (SAMPLES / name).read_text(encoding="utf-8")
    return yaml.safe_load(text) if name.endswith(".yaml") else json.loads(text)


def _frame_lines() -> list[str]:
    return (SAMPLES / "frame_log_line.jsonl").read_text(encoding="utf-8").splitlines()


@pytest.mark.parametrize(("name", "model"), MODEL_SAMPLES.items())
def test_sample_round_trips_through_json(name: str, model: type[BaseModel]) -> None:
    loaded = model.model_validate(_load(name))
    assert model.model_validate_json(loaded.model_dump_json()) == loaded


def test_frame_log_sample_has_a_sent_audio_and_a_recv_transcription_line() -> None:
    lines = [FrameLogLine.model_validate_json(line) for line in _frame_lines()]
    assert [(line.dir, line.type) for line in lines] == [
        ("sent", "audio"),
        ("recv", "transcription"),
    ]
    assert [
        FrameLogLine.model_validate_json(line.model_dump_json()) for line in lines
    ] == lines


def test_simulated_sample_is_a_simulated_caller() -> None:
    assert Scenario.model_validate(_load("scenario_simulated.yaml")).caller_mode == (
        "simulated_caller"
    )


def test_every_exported_schema_has_a_sample() -> None:
    sample_stems = {name.split(".")[0] for name in MODEL_SAMPLES}
    sample_stems -= {"scenario_simulated", "scenario_simulated_bank"}
    sample_stems |= {"frame_log_line"}
    assert set(SCHEMAS) == sample_stems


@pytest.mark.parametrize("model", VERSIONED)
def test_versioned_models_default_to_current_version(model: type[BaseModel]) -> None:
    sample = next(n for n, m in MODEL_SAMPLES.items() if m is model)
    data = {k: v for k, v in _load(sample).items() if k != "schema_version"}
    assert model.model_validate(data).schema_version == SCHEMA_VERSION


@pytest.mark.parametrize("model", UNVERSIONED)
def test_unversioned_models_have_no_schema_version(model: type[BaseModel]) -> None:
    assert "schema_version" not in model.model_fields
