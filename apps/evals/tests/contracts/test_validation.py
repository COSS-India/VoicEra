"""The rules the contracts enforce beyond field types."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from apps.evals.contracts import (
    Behaviour,
    Check,
    Expectations,
    Finding,
    Scenario,
    ScorerResult,
    SocketClosed,
    Target,
    dump_caller_log_event,
    parse_caller_log_event,
)


def _scenario(**overrides: Any) -> dict[str, Any]:
    scenario = {
        "id": "s1",
        "title": "t",
        "layer": "orchestration",
        "language": "mr-IN",
        "persona": "p",
        "goal": "g",
        "behaviours": [
            {
                "id": "b1",
                "type": "interrupt",
                "at": {"event": "agent_speech_start", "turn": 2},
            }
        ],
        "checks": [
            {
                "id": "3.1",
                "scorer": "user_barge_in_yield_ms",
                "op": "<=",
                "value": "expect.barge_in_stop_max_ms",
                "depends_on": ["b1"],
            }
        ],
        "max_duration_s": 60,
    }
    scenario.update(overrides)
    return scenario


def test_minimal_scenario_gets_defaults() -> None:
    scenario = Scenario.model_validate(_scenario())
    assert scenario.schema_version == "1"
    assert scenario.repeats is None
    assert scenario.checks[0].gate is False
    assert scenario.behaviours[0].at.after_s == 0


def test_unknown_field_is_rejected() -> None:
    with pytest.raises(ValidationError, match="extra_forbidden"):
        Scenario.model_validate(_scenario(repeat=3))


def test_scenario_needs_a_check() -> None:
    with pytest.raises(ValidationError):
        Scenario.model_validate(_scenario(checks=[]))


def test_duplicate_check_ids_are_rejected() -> None:
    check = {"id": "1.1", "scorer": "x", "op": "==", "value": True}
    with pytest.raises(ValidationError, match="duplicate check ids"):
        Scenario.model_validate(_scenario(checks=[check, check]))


def test_duplicate_behaviour_ids_are_rejected() -> None:
    behaviour = {"id": "b1", "type": "hangup", "at": {"event": "socket_open"}}
    with pytest.raises(ValidationError, match="duplicate behaviour ids"):
        Scenario.model_validate(_scenario(behaviours=[behaviour, behaviour]))


def test_check_cannot_depend_on_unknown_behaviour() -> None:
    check = {"id": "3.1", "scorer": "x", "op": "<=", "value": 1, "depends_on": ["no"]}
    with pytest.raises(ValidationError, match="unknown behaviours"):
        Scenario.model_validate(_scenario(checks=[check]))


@pytest.mark.parametrize(
    ("value", "kind"),
    [(300, float), (0.5, float), (True, bool), ("expect.reprompt_count", str)],
)
def test_check_value_accepts_literals_and_expectation_refs(
    value: Any, kind: type
) -> None:
    check = Check(id="1", scorer="x", op="==", value=value)
    assert check.value == value
    assert type(check.value) is kind


@pytest.mark.parametrize(
    "value",
    [
        "300",
        "expect.no_such_key",
        "expect.schema_version",
        "expect.reprompt_count\n",
    ],
)
def test_check_value_rejects_other_strings(value: str) -> None:
    with pytest.raises(ValidationError):
        Check(id="1", scorer="x", op="==", value=value)


@pytest.mark.parametrize(
    ("behaviour", "message"),
    [
        ({"type": "pause"}, "needs duration_s"),
        ({"type": "silence"}, "needs duration_s"),
        ({"type": "clip"}, "needs clip"),
    ],
)
def test_behaviour_requires_its_parameters(
    behaviour: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        Behaviour.model_validate(
            {"id": "b", "at": {"event": "socket_open"}, **behaviour}
        )


def test_pitch_band_must_be_ordered() -> None:
    with pytest.raises(ValidationError, match="low < high"):
        Expectations(pitch_band=(300, 100))


@pytest.mark.parametrize("blank", [None, "", "  "])
def test_finding_needs_check_or_description(blank: str | None) -> None:
    finding = {
        "finding_id": "f1",
        "source": "tester",
        "instance": "staging",
        "call_id": "c1",
        "reported_at": "2026-12-02T10:00:00Z",
    }
    with pytest.raises(ValidationError, match="check or a description"):
        Finding.model_validate({**finding, "check": blank, "description": blank})
    assert Finding.model_validate({**finding, "description": "agent cut me off"})


def test_nan_is_rejected() -> None:
    # JSON has no NaN: it would be written as null and read back as "not available".
    with pytest.raises(ValidationError):
        ScorerResult(scorer_id="x", scorer_version=1, value=float("nan"))


def test_target_rejects_unknown_category() -> None:
    with pytest.raises(ValidationError):
        Target(instance="staging", ws_url="wss://x", agent_category="sip")


def test_caller_log_rejects_unknown_event_type() -> None:
    with pytest.raises(ValidationError):
        parse_caller_log_event('{"type": "dtmf", "t": 1.0}')


def test_caller_rating_is_bounded() -> None:
    with pytest.raises(ValidationError):
        parse_caller_log_event(
            '{"type": "caller_rating", "t": 1.0, "rating": 11, "reason": "r"}'
        )


def test_dumped_event_keeps_its_type() -> None:
    event = SocketClosed(t=41.0, by="agent")
    assert parse_caller_log_event(dump_caller_log_event(event)) == event
