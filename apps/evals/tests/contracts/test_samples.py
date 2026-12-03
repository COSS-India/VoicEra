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
    CallArtifactBundle,
    CallResult,
    Expectations,
    Finding,
    Issue,
    Run,
    Scenario,
    Target,
    dump_caller_log_event,
    parse_caller_log_event,
)
from apps.evals.contracts.export import SCHEMAS

SAMPLES = Path(__file__).resolve().parents[2] / "fixtures" / "contracts"

MODEL_SAMPLES: dict[str, type[BaseModel]] = {
    "target.json": Target,
    "call_artifact_bundle.json": CallArtifactBundle,
    "finding.json": Finding,
    "issue.json": Issue,
    "call_result.json": CallResult,
    "run.json": Run,
    "scenario.yaml": Scenario,
    "expectations.yaml": Expectations,
}

# The caller log event types listed on the spec's Contracts tab.
SPEC_EVENT_TYPES = {
    "socket_open",
    "utterance_start",
    "utterance_end",
    "behaviour",
    "behaviour_skipped",
    "clear_audio_received",
    "caller_error",
    "gave_up",
    "caller_rating",
    "socket_closed",
}

VERSIONED = [
    CallArtifactBundle,
    Finding,
    Issue,
    CallResult,
    Run,
    Scenario,
    Expectations,
]


def _load(name: str) -> Any:
    text = (SAMPLES / name).read_text(encoding="utf-8")
    return yaml.safe_load(text) if name.endswith(".yaml") else json.loads(text)


def _caller_log() -> list[str]:
    return (SAMPLES / "caller_log.jsonl").read_text(encoding="utf-8").splitlines()


@pytest.mark.parametrize(("name", "model"), MODEL_SAMPLES.items())
def test_sample_round_trips_through_json(name: str, model: type[BaseModel]) -> None:
    loaded = model.model_validate(_load(name))
    assert model.model_validate_json(loaded.model_dump_json()) == loaded


def test_caller_log_sample_has_every_event_type_and_round_trips() -> None:
    events = [parse_caller_log_event(line) for line in _caller_log()]
    assert {e.type for e in events} == SPEC_EVENT_TYPES
    assert [parse_caller_log_event(dump_caller_log_event(e)) for e in events] == events


def test_every_exported_schema_has_a_sample() -> None:
    sample_stems = {name.split(".")[0] for name in MODEL_SAMPLES} | {"caller_log_event"}
    assert set(SCHEMAS) == sample_stems


@pytest.mark.parametrize("model", VERSIONED)
def test_versioned_models_default_to_current_version(model: type[BaseModel]) -> None:
    sample = next(n for n, m in MODEL_SAMPLES.items() if m is model)
    data = {k: v for k, v in _load(sample).items() if k != "schema_version"}
    assert model.model_validate(data).schema_version == SCHEMA_VERSION
