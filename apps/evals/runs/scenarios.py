"""Scenario loader: one versioned YAML file per scenario (PRD S5-R1), validated."""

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
_START_FORMS = (
    "must be after_bot_stops, {at_s: N} or {during_bot_speech_offset_s: N}, with N >= 0"
)


class ScenarioError(ValueError):
    """A scenario file, or folder, that cannot be used."""


def _field(error: ErrorDetails, data: Any) -> str:
    """The field of one error as it is written in the file, e.g. ``turns.1.start``.

    Pydantic's location can hold parts that are not in the file, such as ``[key]`` for a
    bad mapping key, so a part is kept only if it is there, or is the missing field.
    """
    loc = error["loc"]
    parts = []
    for i, key in enumerate(loc):
        if isinstance(data, dict) and key in data:
            data = data[key]
        elif isinstance(data, list) and isinstance(key, int):
            data = data[key]
        elif not (error["type"] == "missing" and i == len(loc) - 1):
            continue
        parts.append(str(key))
    return ".".join(parts)


def _problem(error: ErrorDetails, data: Any) -> tuple[str, str]:
    """The field and reason of one error."""
    loc = error["loc"]
    # ``start`` takes one of three forms, and Pydantic says why each one failed. Which
    # one the author meant is unknown, so all of that becomes one line naming the forms.
    if loc[:1] == ("turns",) and loc[2:3] == ("start",) and len(loc) > 3:
        return ".".join(map(str, loc[:3])), _START_FORMS
    return _field(error, data), error["msg"]


def load_scenario(path: Path) -> Scenario:
    """The scenario in one file. Raises ``ScenarioError`` naming the file, field and reason."""
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ScenarioError(f"{path}: {exc.strerror}") from exc
    try:
        data = yaml.load(raw, Loader=_UniqueKeyLoader)
    # Everything: on a bad file the loader also raises KeyError, IndexError,
    # AttributeError, RecursionError and others, not only YAMLError.
    except Exception as exc:
        kind = type(exc).__name__
        raise ScenarioError(f"{path}: cannot parse YAML ({kind}: {exc})") from exc
    try:
        return Scenario.model_validate(data)
    except ValidationError as exc:
        lines = (
            ": ".join(filter(None, (str(path), *_problem(e, data))))
            for e in exc.errors()
        )
        raise ScenarioError("\n".join(dict.fromkeys(lines))) from exc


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
        if Path(name).suffix.lower() in _SUFFIXES
    )
    return paths, errors


def load_scenarios(folder: Path) -> dict[str, Scenario]:
    """Every ``.yaml`` and ``.yml`` scenario (any letter case) under ``folder``, by id.

    In path order. Raises ``ScenarioError`` listing every bad file, one problem per
    entry, or saying that there is nothing to load.
    """
    try:
        is_folder = folder.is_dir()
    except OSError as exc:  # e.g. the parent is unreadable, or the name is too long
        raise ScenarioError(f"{folder}: {exc.strerror}") from exc
    if not is_folder:
        raise ScenarioError(f"{folder}: not a folder")
    paths, errors = _scenario_paths(folder)
    if not paths and not errors:
        raise ScenarioError(f"{folder}: no .yaml or .yml files")
    scenarios: dict[str, Scenario] = {}
    sources: dict[str, Path] = {}  # the first file that used each id
    for path in paths:
        try:
            scenario = load_scenario(path)
        except ScenarioError as exc:
            errors.append(str(exc))
            continue
        first = sources.setdefault(scenario.id, path)
        if first == path:
            scenarios[scenario.id] = scenario
        else:
            errors.append(
                f"{path}: id: duplicate scenario id {scenario.id!r}, already used by {first}"
            )
    if errors:
        raise ScenarioError("\n".join(errors))
    return scenarios
