"""Keypad (DTMF) entries in stored transcripts."""

import pytest

from apps.runtime.services.privacy.redaction import redact_turns

PROMPT = "कृपया कीपॅडवर टाइप करा आणि # दाबा"


@pytest.mark.parametrize(
    "typed", ["DTMF: 1234#", "DTMF: 482913#", "DTMF: 20251234#", "DTMF: 4521873690#"]
)
def test_keypad_ids_are_redacted_without_otp_keyword(typed):
    stored = redact_turns([("assistant", PROMPT), ("user", typed)])[1]
    assert stored == "DTMF: [REDACTED_TEXT]#"


@pytest.mark.parametrize("typed", ["DTMF: 1#", "DTMF: 12#"])
def test_menu_choices_are_kept(typed):
    assert redact_turns([("assistant", PROMPT), ("user", typed)])[1] == typed
