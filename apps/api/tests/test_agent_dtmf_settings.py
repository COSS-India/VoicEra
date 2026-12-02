"""behaviour.dtmf survives API validation and storage."""

import pytest
from app.models.schemas import AgentBehaviour
from pydantic import ValidationError


def test_dtmf_defaults_off():
    assert AgentBehaviour().model_dump()["dtmf"] == {
        "enabled": False, "timeout_secs": 3.0, "termination_digit": "#", "prefix": "DTMF: ",
    }


def test_dtmf_is_kept_after_validation():
    b = AgentBehaviour.model_validate({"dtmf": {"enabled": True, "timeout_secs": 4}})
    assert b.model_dump()["dtmf"]["enabled"] is True
    assert b.model_dump()["dtmf"]["timeout_secs"] == 4


@pytest.mark.parametrize(
    "bad", [{"termination_digit": "5"}, {"timeout_secs": 0}, {"timeout_secs": 60}]
)
def test_dtmf_rejects_bad_values(bad):
    with pytest.raises(ValidationError):
        AgentBehaviour.model_validate({"dtmf": bad})
