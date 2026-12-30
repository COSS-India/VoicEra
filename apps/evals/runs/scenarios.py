"""Scenario loader: one versioned YAML file per scenario (PRD S5-R1), checked against the contract."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError
from pydantic_core import ErrorDetails

from apps.evals.common.config import _UniqueKeyLoader
from apps.evals.contracts import Scenario

_SUFFIXES = (".yaml", ".yml")


class ScenarioError(ValueError):
    """A scenario file, or folder, that cannot be used."""


def _field(error: ErrorDetails, data: Any) -> str:
    """The field of one error as it is written in the file, e.g. ``turns.1.start``.

    Pydantic also puts the name of each union member it tried into the location. Those
    are not in the file, so a part is kept only if it is there, or is the missing field.
    """
    loc = error["loc"]
    parts = []
    for i, key in enumerate(loc):
        if isinstance(data, dict) and key in data or (
            isinstance(data, list) and isinstance(key, int)
        ):
            data = data[key]
        elif not (error["type"] == "missing" and i == len(loc) - 1):
            continue
        parts.append(str(key))
    return ".".join(parts)


def load_scenario(path: Path) -> Scenario:
    """The scenario in one file. Raises ``ScenarioError`` naming the file, field and reason."""
    try:
        data = yaml.load(path.read_bytes(), Loader=_UniqueKeyLoader)
    except OSError as exc:
        raise ScenarioError(f"{path}: {exc.strerror}") from exc
    # The last two come from PyYAML itself: a date with month 13, and a list used as a key.
    except (yaml.YAMLError, ValueError, TypeError) as exc:
        raise ScenarioError(f"{path}: {exc}") from exc
    try:
        return Scenario.model_validate(data)
    except ValidationError as exc:
        lines = (
            ": ".join(filter(None, (str(path), _field(e, data), e["msg"])))
            for e in exc.errors()
        )
        raise ScenarioError("\n".join(lines)) from exc


def load_scenarios(folder: Path) -> dict[str, Scenario]:
    """Every ``.yaml`` and ``.yml`` scenario under ``folder``, by id, in path order."""
    paths = sorted(
        p for p in folder.rglob("*") if p.suffix in _SUFFIXES and not p.is_dir()
    )
    scenarios: dict[str, Scenario] = {}
    sources: dict[str, Path] = {}
    for path in paths:
        scenario = load_scenario(path)
        if scenario.id in scenarios:
            raise ScenarioError(
                f"{path}: id: duplicate scenario id {scenario.id!r}, "
                f"already used by {sources[scenario.id]}"
            )
        scenarios[scenario.id] = scenario
        sources[scenario.id] = path
    return scenarios
