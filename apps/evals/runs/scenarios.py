"""Scenario loader: one versioned YAML file per scenario (PRD S5-R1), checked against the contract."""

from __future__ import annotations

import os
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


def _scenario_paths(folder: Path) -> tuple[list[Path], list[str]]:
    """The scenario files under ``folder``, sorted, and the folders that cannot be read.

    ``Path.rglob`` is not used: it skips an unreadable folder without saying so.
    """
    errors: list[str] = []
    paths = sorted(
        Path(root) / name
        for root, _, names in os.walk(
            folder, onerror=lambda e: errors.append(f"{e.filename}: {e.strerror}")
        )
        for name in names
        if Path(name).suffix in _SUFFIXES
    )
    return paths, errors


def load_scenarios(folder: Path) -> dict[str, Scenario]:
    """Every ``.yaml`` and ``.yml`` scenario under ``folder``, by id, in path order.

    Raises ``ScenarioError`` listing every bad file, one problem per entry, or saying
    that there is nothing to load.
    """
    if not folder.is_dir():
        raise ScenarioError(f"{folder}: not a folder")
    paths, errors = _scenario_paths(folder)
    if not paths and not errors:
        raise ScenarioError(f"{folder}: no .yaml or .yml files")
    scenarios: dict[str, Scenario] = {}
    sources: dict[str, Path] = {}
    for path in paths:
        try:
            scenario = load_scenario(path)
        except ScenarioError as exc:
            errors.append(str(exc))
            continue
        if scenario.id in scenarios:
            errors.append(
                f"{path}: id: duplicate scenario id {scenario.id!r}, "
                f"already used by {sources[scenario.id]}"
            )
            continue
        scenarios[scenario.id] = scenario
        sources[scenario.id] = path
    if errors:
        raise ScenarioError("\n".join(errors))
    return scenarios
