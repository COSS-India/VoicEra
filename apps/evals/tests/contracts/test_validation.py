"""The rules the models enforce, one failing case each."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from apps.evals.contracts import (
    Finding,
    RuleResult,
    Run,
    Scenario,
    ScenarioTurn,
    Target,
    TestCall,
)

SAMPLES = Path(__file__).resolve().parents[2] / "fixtures" / "contracts"


def _scripted() -> dict[str, Any]:
    return yaml.safe_load((SAMPLES / "scenario.yaml").read_text(encoding="utf-8"))


def _simulated() -> dict[str, Any]:
    return yaml.safe_load(
        (SAMPLES / "scenario_simulated.yaml").read_text(encoding="utf-8")
    )


def _finding() -> dict[str, Any]:
    return json.loads((SAMPLES / "finding.json").read_text(encoding="utf-8"))


def _target(**changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "target_id": "staging-agent",
        "label": "Staging agent",
        "runtime_ws_base": "wss://runtime.staging.example.com",
        "api_base_url": "https://api.staging.example.com",
        "org_id": "org_123",
        "agent_id": "agent_456",
        "production": False,
    }
    return {**base, **changes}


def _turn(**fields: Any) -> dict[str, Any]:
    return {"start": "after_bot_stops", **fields}


def _scenario(**changes: Any) -> dict[str, Any]:
    return {**copy.deepcopy(_scripted()), **changes}


def test_samples_are_valid() -> None:
    assert Scenario.model_validate(_scripted())
    assert Scenario.model_validate(_simulated())


def test_unknown_field_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Scenario.model_validate({**_scripted(), "extra_field": 1})


def test_nan_is_rejected() -> None:
    with pytest.raises(ValidationError):
        RuleResult(
            rule_id="r",
            call_ref="c",
            turn=None,
            measure="m",
            value=float("nan"),
            limit=1.0,
            verdict="pass",
        )


def test_unknown_language_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Scenario.model_validate(_scenario(language="hi"))


def test_unknown_layer_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Finding.model_validate({**_finding(), "layer": "stt"})


def test_unknown_condition_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Scenario.model_validate(_scenario(condition="windy"))


def test_target_requires_its_fields() -> None:
    with pytest.raises(ValidationError):
        Target.model_validate({"target_id": "t"})


def test_target_requires_production() -> None:
    data = {k: v for k, v in _target().items() if k != "production"}
    with pytest.raises(ValidationError):
        Target.model_validate(data)


@pytest.mark.parametrize(
    ("field", "value"),
    [("allow_production", False), ("token_ref", "voicera_target.staging-agent")],
)
def test_target_rejects_removed_fields(field: str, value: Any) -> None:
    with pytest.raises(ValidationError):
        Target.model_validate(_target(**{field: value}))


def test_target_token_ref_is_derived() -> None:
    target = Target.model_validate(_target(target_id="staging-agent"))
    assert target.token_ref == "voicera_target.staging-agent"


@pytest.mark.parametrize("bad_id", ["A", "a/b", "", "a" * 41])
def test_target_id_rejects_bad_format(bad_id: str) -> None:
    with pytest.raises(ValidationError):
        Target.model_validate(_target(target_id=bad_id))


def test_run_allow_production_defaults_false() -> None:
    data = json.loads((SAMPLES / "run.json").read_text(encoding="utf-8"))
    data.pop("allow_production", None)
    data["targets"] = [_target()]
    assert Run.model_validate(data).allow_production is False
    assert Run.model_validate({**data, "allow_production": True}).allow_production is True


def test_call_without_simulated_validates_with_none() -> None:
    data = json.loads((SAMPLES / "test_call.json").read_text(encoding="utf-8"))
    del data["simulated"]
    assert TestCall.model_validate(data).simulated is None


# --- ScenarioTurn ---------------------------------------------------------------


@pytest.mark.parametrize(
    "start",
    ["after_bot_stops", {"at_s": 12.0}, {"during_bot_speech_offset_s": 1.5}],
)
def test_turn_accepts_the_three_start_forms(start: Any) -> None:
    assert ScenarioTurn.model_validate({"text": "hello", "start": start})


@pytest.mark.parametrize("start", [{"at_s": -1}, {"during_bot_speech_offset_s": -1}])
def test_turn_start_offsets_cannot_be_negative(start: Any) -> None:
    with pytest.raises(ValidationError):
        ScenarioTurn.model_validate({"text": "hello", "start": start})


def test_turn_start_is_required() -> None:
    with pytest.raises(ValidationError):
        ScenarioTurn.model_validate({"text": "hello"})


def test_turn_rejects_both_audio_and_text() -> None:
    with pytest.raises(ValidationError, match="not both"):
        ScenarioTurn.model_validate(
            _turn(audio="a.wav", known_text="k", text="hello", behaviour="talk_over")
        )


@pytest.mark.parametrize("behaviour", [None, "talk_over"])
def test_turn_needs_audio_or_text_for_speaking_behaviours(
    behaviour: str | None,
) -> None:
    with pytest.raises(ValidationError, match="exactly one"):
        ScenarioTurn.model_validate(_turn(behaviour=behaviour))


def test_turn_with_audio_needs_known_text() -> None:
    with pytest.raises(ValidationError, match="known_text"):
        ScenarioTurn.model_validate(_turn(audio="a.wav"))


@pytest.mark.parametrize(
    "behaviour", ["repeat_previous", "hello_after_silence", "hang_up_mid_answer"]
)
def test_turn_may_have_neither_audio_nor_text_for_other_behaviours(
    behaviour: str,
) -> None:
    assert ScenarioTurn.model_validate(_turn(behaviour=behaviour))


# --- Scenario -------------------------------------------------------------------


def test_scripted_scenario_needs_a_turn() -> None:
    with pytest.raises(ValidationError, match="at least one turn"):
        Scenario.model_validate(_scenario(turns=[]))


def test_scripted_scenario_takes_no_brief() -> None:
    with pytest.raises(ValidationError, match="no brief"):
        Scenario.model_validate(_scenario(brief=_simulated()["brief"]))


def test_simulated_scenario_needs_a_brief() -> None:
    data = {k: v for k, v in _simulated().items() if k != "brief"}
    with pytest.raises(ValidationError, match="needs a brief"):
        Scenario.model_validate(data)


def test_simulated_scenario_takes_no_turns() -> None:
    with pytest.raises(ValidationError, match="no turns"):
        Scenario.model_validate({**_simulated(), "turns": [_turn(text="hello")]})


def test_first_turn_cannot_be_repeat_previous() -> None:
    turns = [_turn(behaviour="repeat_previous"), _turn(text="hello")]
    with pytest.raises(ValidationError, match="first turn"):
        Scenario.model_validate(_scenario(turns=turns))


def test_repeat_previous_is_fine_after_the_first_turn() -> None:
    turns = [_turn(text="hello"), _turn(behaviour="repeat_previous")]
    assert Scenario.model_validate(_scenario(turns=turns))


def test_duplicate_rule_ids_are_listed() -> None:
    rule = {"id": "dup", "measure": "m", "limit": 1.0, "severity": "minor"}
    other = {"id": "ok", "measure": "m", "limit": 1.0, "severity": "minor"}
    with pytest.raises(ValidationError, match=r"duplicate rule ids \['dup'\]"):
        Scenario.model_validate(_scenario(rules=[rule, other, rule]))


def test_expected_answer_is_required() -> None:
    data = {k: v for k, v in _scripted().items() if k != "expected_answer"}
    with pytest.raises(ValidationError):
        Scenario.model_validate(data)


def test_scenario_defaults() -> None:
    data = {
        k: v
        for k, v in _scripted().items()
        if k not in ("condition", "repeat", "max_duration_s")
    }
    scenario = Scenario.model_validate(data)
    assert (scenario.condition, scenario.repeat, scenario.max_duration_s) == (
        "clean",
        1,
        180,
    )


@pytest.mark.parametrize("field", ["version", "repeat"])
def test_scenario_version_and_repeat_start_at_one(field: str) -> None:
    with pytest.raises(ValidationError):
        Scenario.model_validate(_scenario(**{field: 0}))


def test_scenario_max_duration_must_be_positive() -> None:
    with pytest.raises(ValidationError):
        Scenario.model_validate(_scenario(max_duration_s=0))


def test_simulated_brief_has_role_and_facts() -> None:
    brief = Scenario.model_validate(_simulated()).brief
    assert brief is not None
    assert brief.role == "cotton farmer"
    assert brief.facts == {"crop": "cotton", "district": "Yavatmal"}


def test_brief_facts_default_to_empty() -> None:
    data = _simulated()
    del data["brief"]["facts"]
    brief = Scenario.model_validate(data).brief
    assert brief is not None
    assert brief.facts == {}


@pytest.mark.parametrize("role", [None, "  "])
def test_brief_requires_non_blank_role(role: str | None) -> None:
    data = _simulated()
    if role is None:
        del data["brief"]["role"]
    else:
        data["brief"]["role"] = role
    with pytest.raises(ValidationError, match="role"):
        Scenario.model_validate(data)


@pytest.mark.parametrize("facts", [{"  ": "cotton"}, {"crop": "  "}])
def test_brief_rejects_blank_fact_name_or_value(facts: dict[str, str]) -> None:
    data = _simulated()
    data["brief"]["facts"] = facts
    with pytest.raises(ValidationError):
        Scenario.model_validate(data)


def test_brief_rejects_old_crop_and_district_keys() -> None:
    data = _simulated()
    data["brief"] = {**data["brief"], "crop": "cotton", "district": "Yavatmal"}
    with pytest.raises(ValidationError, match="crop"):
        Scenario.model_validate(data)


def test_expected_answer_subject_defaults_to_none() -> None:
    expected = {
        k: v for k, v in _scripted()["expected_answer"].items() if k != "subject"
    }
    scenario = Scenario.model_validate(_scenario(expected_answer=expected))
    assert scenario.expected_answer.subject is None


def test_scenario_rejects_old_caller_mode() -> None:
    with pytest.raises(ValidationError):
        Scenario.model_validate({**_simulated(), "caller_mode": "simulated_farmer"})


def test_call_rejects_old_end_reason() -> None:
    data = json.loads((SAMPLES / "test_call.json").read_text(encoding="utf-8"))
    with pytest.raises(ValidationError):
        TestCall.model_validate({**data, "end_reason": "farmer_gave_up"})


def test_expected_answer_rejects_old_crop_field() -> None:
    expected = {**_scripted()["expected_answer"], "crop": "cotton"}
    with pytest.raises(ValidationError):
        Scenario.model_validate(_scenario(expected_answer=expected))
