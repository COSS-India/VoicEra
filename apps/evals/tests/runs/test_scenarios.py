"""Scenario loader: valid files, bad files and folders of files."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
import yaml

from apps.evals.runs.scenarios import ScenarioError, load_scenario, load_scenarios

SAMPLES = Path(__file__).resolve().parents[2] / "fixtures" / "contracts"


def test_scripted_file_loads() -> None:
    scenario = load_scenario(SAMPLES / "scenario.yaml")
    assert (scenario.id, scenario.version, scenario.caller_mode) == (
        "cotton-pink-bollworm-01",
        3,
        "scripted",
    )
    assert scenario.turns[0].known_text == "कापूस पकावर गुलाबी बोंडअळी कशी रोखायची?"


def test_simulated_farmer_file_loads() -> None:
    scenario = load_scenario(SAMPLES / "scenario_simulated.yaml")
    assert scenario.caller_mode == "simulated_farmer"
    assert scenario.brief is not None and scenario.brief.district == "Yavatmal"


def _sample(name: str = "scenario.yaml") -> dict[str, Any]:
    return yaml.safe_load((SAMPLES / name).read_text(encoding="utf-8"))


def _write(path: Path, data: dict[str, Any]) -> Path:
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return path


def _error(path: Path) -> str:
    with pytest.raises(ScenarioError) as caught:
        load_scenario(path)
    return str(caught.value)


def test_schema_error_names_file_and_field(tmp_path: Path) -> None:
    path = _write(tmp_path / "bad.yaml", {**_sample(), "version": 0})
    assert _error(path) == f"{path}: version: Input should be greater than or equal to 1"


@pytest.mark.parametrize(
    ("turn", "fields"),
    [
        ({"text": "हो"}, {"start"}),
        ({"text": "हो", "start": "soon"}, {"start"}),
        ({"text": "हो", "start": [12]}, {"start"}),
        (
            {"text": "हो", "start": {"at_s": -1}},
            # Each form ``start`` can take reports what is wrong with it.
            {"start", "start.at_s", "start.during_bot_speech_offset_s"},
        ),
        (
            {"text": "हो", "start": "after_bot_stops", "expect": {"x_s": "soon"}},
            {"expect.x_s"},
        ),
    ],
)
def test_nested_field_is_named_as_written_in_the_file(
    tmp_path: Path, turn: dict[str, Any], fields: set[str]
) -> None:
    data = _sample()
    data["turns"][1] = turn
    path = _write(tmp_path / "bad.yaml", data)
    lines = _error(path).splitlines()
    assert all(line.startswith(f"{path}: ") for line in lines)
    named = {line.removeprefix(f"{path}: ").split(": ")[0] for line in lines}
    assert named == {f"turns.1.{field}" for field in fields}


def test_every_schema_error_is_listed(tmp_path: Path) -> None:
    data = _sample("scenario_simulated.yaml")
    del data["brief"]["crop"]
    data["language"] = "en"
    path = _write(tmp_path / "bad.yaml", data)
    assert _error(path).splitlines() == [
        f"{path}: language: Input should be 'mr'",
        f"{path}: brief.crop: Field required",
    ]


@pytest.mark.parametrize(
    "changes",
    [{"turns": []}, {"caller_mode": "simulated_farmer"}],
)
def test_whole_scenario_error_names_file_and_reason(
    tmp_path: Path, changes: dict[str, Any]
) -> None:
    path = _write(tmp_path / "bad.yaml", {**_sample(), **changes})
    # No single field is at fault, so the message has no empty field slot.
    assert _error(path) == (
        f"{path}: Value error, a scripted scenario needs at least one turn and no brief; "
        "a simulated_farmer scenario needs a brief and no turns"
    )


@pytest.mark.parametrize(
    "content",
    [
        pytest.param(b"id: [unclosed", id="broken-yaml"),
        pytest.param(b"version: 2026-13-45", id="impossible-date"),
        pytest.param("description: café".encode("latin-1"), id="not-utf8"),
        pytest.param(b"id: a\n---\nid: b\n", id="two-documents"),
    ],
)
def test_unparsable_file_names_the_file(tmp_path: Path, content: bytes) -> None:
    path = tmp_path / "bad.yaml"
    path.write_bytes(content)
    assert _error(path).startswith(f"{path}: ")


@pytest.mark.parametrize(
    "content",
    [pytest.param(b"", id="empty"), pytest.param(b"- id: a\n", id="list")],
)
def test_file_that_is_not_a_mapping_names_the_file(
    tmp_path: Path, content: bytes
) -> None:
    path = tmp_path / "bad.yaml"
    path.write_bytes(content)
    assert _error(path).startswith(f"{path}: Input should be a valid dictionary")


@pytest.mark.parametrize(
    ("old", "new", "key"),
    [
        ("version: 3\n", "version: 3\nversion: 4\n", "version"),
        ("    start: {at_s: 12.0}\n", "    start: {at_s: 12.0, at_s: 1.0}\n", "at_s"),
    ],
    ids=["top-level", "nested"],
)
def test_repeated_key_fails(tmp_path: Path, old: str, new: str, key: str) -> None:
    text = (SAMPLES / "scenario.yaml").read_text(encoding="utf-8")
    assert old in text
    path = tmp_path / "bad.yaml"
    path.write_text(text.replace(old, new), encoding="utf-8")
    message = _error(path)
    assert message.startswith(f"{path}: ")
    assert f"duplicate key '{key}'" in message


def test_unhashable_key_fails_with_the_file_named(tmp_path: Path) -> None:
    path = tmp_path / "bad.yaml"
    path.write_bytes(b"? [a, b]\n: 1\n")
    assert _error(path).startswith(f"{path}: ")


def test_missing_file_names_the_file(tmp_path: Path) -> None:
    path = tmp_path / "gone.yaml"
    assert _error(path) == f"{path}: No such file or directory"


def test_folder_given_as_a_file_names_it(tmp_path: Path) -> None:
    assert _error(tmp_path) == f"{tmp_path}: Is a directory"


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read any file")
def test_unreadable_file_names_the_file(tmp_path: Path) -> None:
    path = _write(tmp_path / "locked.yaml", _sample())
    path.chmod(0)
    assert _error(path) == f"{path}: Permission denied"


def _scenario_file(path: Path, scenario_id: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    return _write(path, {**_sample(), "id": scenario_id})


def test_folder_loads_every_yaml_and_yml_file_in_path_order(tmp_path: Path) -> None:
    # Written out of order. Path order also differs from "own files, then subfolders".
    for name, scenario_id in [
        ("c.yaml", "third"),
        ("a/deep/z.yml", "first"),
        ("b.yml", "second"),
    ]:
        _scenario_file(tmp_path / name, scenario_id)
    (tmp_path / "notes.md").write_text("not a scenario: [", encoding="utf-8")
    scenarios = load_scenarios(tmp_path)
    assert list(scenarios) == ["first", "second", "third"]
    assert [s.id for s in scenarios.values()] == list(scenarios)


def test_folder_named_like_a_scenario_file_is_searched_not_read(tmp_path: Path) -> None:
    _scenario_file(tmp_path / "old.yaml" / "a.yaml", "only")
    assert list(load_scenarios(tmp_path)) == ["only"]


def test_two_files_with_the_same_id_fail_naming_both(tmp_path: Path) -> None:
    first = _scenario_file(tmp_path / "a.yaml", "cotton-01")
    second = _scenario_file(tmp_path / "sub" / "b.yml", "cotton-01")
    # A different version does not make it a different scenario.
    _write(second, {**_sample(), "id": "cotton-01", "version": 4})
    with pytest.raises(ScenarioError) as caught:
        load_scenarios(tmp_path)
    assert str(caught.value) == (
        f"{second}: id: duplicate scenario id 'cotton-01', already used by {first}"
    )
