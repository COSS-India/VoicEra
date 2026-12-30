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
    ("turn", "field"),
    [
        ({"text": "हो"}, "start: Field required"),
        (
            {"text": "हो", "start": "after_bot_stops", "expect": {"x_s": "soon"}},
            "expect.x_s: Input should be a valid number, "
            "unable to parse string as a number",
        ),
    ],
)
def test_nested_field_is_named_as_written_in_the_file(
    tmp_path: Path, turn: dict[str, Any], field: str
) -> None:
    data = _sample()
    data["turns"][1] = turn
    path = _write(tmp_path / "bad.yaml", data)
    assert _error(path) == f"{path}: turns.1.{field}"


START_FORMS = (
    "must be after_bot_stops, {at_s: N} or {during_bot_speech_offset_s: N}, "
    "with N >= 0"
)


@pytest.mark.parametrize(
    "start",
    [
        "soon",
        None,
        [12],
        {"at_s": -1},
        {"during_bot_speech_offset_s": "soon"},
        {"at_s": 1, "during_bot_speech_offset_s": 1},
    ],
)
def test_bad_start_gives_one_line_saying_what_is_allowed(
    tmp_path: Path, start: object
) -> None:
    data = _sample()
    data["turns"][1]["start"] = start
    path = _write(tmp_path / "bad.yaml", data)
    assert _error(path) == f"{path}: turns.1.start: {START_FORMS}"


def test_bad_starts_in_two_turns_give_a_line_each(tmp_path: Path) -> None:
    data = _sample()
    data["turns"][0]["start"] = "soon"
    data["turns"][1]["start"] = "soon"
    path = _write(tmp_path / "bad.yaml", data)
    assert _error(path).splitlines() == [
        f"{path}: turns.0.start: {START_FORMS}",
        f"{path}: turns.1.start: {START_FORMS}",
    ]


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


def _folder_error(folder: Path) -> str:
    with pytest.raises(ScenarioError) as caught:
        load_scenarios(folder)
    return str(caught.value)


def test_every_bad_file_in_a_folder_is_reported(tmp_path: Path) -> None:
    broken = tmp_path / "a.yaml"
    broken.write_bytes(b"")
    _scenario_file(tmp_path / "b.yaml", "cotton-01")
    invalid = _write(tmp_path / "c.yaml", {**_sample(), "version": 0})
    repeated = _scenario_file(tmp_path / "d.yaml", "cotton-01")
    dangling = tmp_path / "e.yaml"
    dangling.symlink_to(tmp_path / "gone")
    lines = _folder_error(tmp_path).splitlines()
    assert [line.split(": ")[0] for line in lines] == [
        str(p) for p in (broken, invalid, repeated, dangling)
    ]


def test_missing_folder_is_an_error(tmp_path: Path) -> None:
    folder = tmp_path / "gone"
    assert _folder_error(folder) == f"{folder}: not a folder"


def test_file_given_as_a_folder_is_an_error(tmp_path: Path) -> None:
    path = _scenario_file(tmp_path / "a.yaml", "cotton-01")
    assert _folder_error(path) == f"{path}: not a folder"


def test_folder_without_scenario_files_is_an_error(tmp_path: Path) -> None:
    (tmp_path / "notes.md").write_text("nothing here", encoding="utf-8")
    assert _folder_error(tmp_path) == f"{tmp_path}: no .yaml or .yml files"


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read any folder")
def test_unreadable_subfolder_is_reported_not_skipped(tmp_path: Path) -> None:
    _scenario_file(tmp_path / "a.yaml", "cotton-01")
    locked = _scenario_file(tmp_path / "locked" / "b.yaml", "cotton-02").parent
    locked.chmod(0)
    try:
        assert _folder_error(tmp_path) == f"{locked}: Permission denied"
    finally:
        locked.chmod(0o755)


@pytest.mark.parametrize(
    ("content", "failure"),
    [
        pytest.param(b"x: !!bool maybe", "KeyError: 'maybe'", id="bool"),
        pytest.param(b"x: !!int ''", "IndexError: ", id="int"),
        pytest.param(b"x: !!timestamp abc", "AttributeError: ", id="timestamp"),
        pytest.param(b"[" * 2000, "RecursionError: ", id="deep-nesting"),
    ],
)
def test_any_parse_failure_is_a_scenario_error(
    tmp_path: Path, content: bytes, failure: str
) -> None:
    path = tmp_path / "bad.yaml"
    path.write_bytes(content)
    assert _error(path).startswith(f"{path}: cannot parse YAML ({failure}")


def test_a_file_that_crashes_the_parser_does_not_hide_the_others(
    tmp_path: Path,
) -> None:
    crashes = tmp_path / "a.yaml"
    crashes.write_bytes(b"x: !!bool maybe")
    invalid = _write(tmp_path / "b.yaml", {**_sample(), "version": 0})
    assert _folder_error(tmp_path).splitlines() == [
        f"{crashes}: cannot parse YAML (KeyError: 'maybe')",
        f"{invalid}: version: Input should be greater than or equal to 1",
    ]


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read any folder")
def test_folder_under_an_unreadable_folder_names_it(tmp_path: Path) -> None:
    parent = tmp_path / "locked"
    folder = parent / "scenarios"
    folder.mkdir(parents=True)
    parent.chmod(0)
    try:
        assert _folder_error(folder) == f"{folder}: Permission denied"
    finally:
        parent.chmod(0o755)


def test_folder_name_too_long_names_it(tmp_path: Path) -> None:
    folder = tmp_path / ("x" * 300)
    assert _folder_error(folder) == f"{folder}: File name too long"


def test_suffix_case_does_not_hide_a_file(tmp_path: Path) -> None:
    _scenario_file(tmp_path / "a.YAML", "first")
    _scenario_file(tmp_path / "b.Yml", "second")
    assert list(load_scenarios(tmp_path)) == ["first", "second"]


def test_an_invalid_file_with_an_upper_case_suffix_fails(tmp_path: Path) -> None:
    _scenario_file(tmp_path / "a.yaml", "first")
    invalid = _write(tmp_path / "b.YML", {**_sample(), "version": 0})
    assert _folder_error(tmp_path).startswith(f"{invalid}: version: ")


def test_symlinked_subfolder_is_not_followed(tmp_path: Path) -> None:
    folder = tmp_path / "scenarios"
    _scenario_file(folder / "a.yaml", "real")
    outside = _scenario_file(tmp_path / "outside" / "b.yaml", "linked").parent
    (folder / "link").symlink_to(outside, target_is_directory=True)
    assert list(load_scenarios(folder)) == ["real"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read any folder")
def test_folder_holding_only_an_unreadable_subfolder_reports_that(
    tmp_path: Path,
) -> None:
    locked = _scenario_file(tmp_path / "locked" / "a.yaml", "hidden").parent
    locked.chmod(0)
    try:
        # Not "no .yaml or .yml files": there may be some, they cannot be listed.
        assert _folder_error(tmp_path) == f"{locked}: Permission denied"
    finally:
        locked.chmod(0o755)


def test_every_later_duplicate_is_reported_against_the_first(tmp_path: Path) -> None:
    first, second, third = (
        _scenario_file(tmp_path / name, "cotton-01")
        for name in ("a.yaml", "b.yaml", "c.yaml")
    )
    reason = f"id: duplicate scenario id 'cotton-01', already used by {first}"
    assert _folder_error(tmp_path).splitlines() == [
        f"{second}: {reason}",
        f"{third}: {reason}",
    ]


def test_a_bad_mapping_key_is_named_without_pydantic_markers(tmp_path: Path) -> None:
    data = _sample()
    data["turns"][1]["expect"] = {1: 2}
    path = _write(tmp_path / "bad.yaml", data)
    # Pydantic locates this at ``...expect.1.[key]``; ``[key]`` is not in the file.
    assert _error(path) == f"{path}: turns.1.expect.1: Input should be a valid string"
