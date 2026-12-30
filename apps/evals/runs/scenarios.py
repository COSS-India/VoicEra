"""Scenario loader: one versioned YAML file per scenario (PRD S5-R1), checked against the contract."""

from __future__ import annotations

from pathlib import Path

import yaml

from apps.evals.contracts import Scenario


def load_scenario(path: Path) -> Scenario:
    """The scenario in one file."""
    return Scenario.model_validate(yaml.safe_load(path.read_bytes()))
