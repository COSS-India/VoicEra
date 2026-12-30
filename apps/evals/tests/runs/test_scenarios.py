"""Scenario loader: valid files, bad files and folders of files."""

from __future__ import annotations

from pathlib import Path

from apps.evals.runs.scenarios import load_scenario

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
