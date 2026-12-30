"""Tests for transcript PII redaction (VE-122, VE-221)."""

from __future__ import annotations

import re
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from apps.runtime.services.pipecat.events.logging import register_turn_logging_handlers
from apps.runtime.services.privacy.number_words import normalise
from apps.runtime.services.privacy.redaction import (
    log_patcher,
    redact_if_enabled,
    redact_progress_if_enabled,
    redact_text,
    redact_turns,
)
from apps.runtime.services.privacy.rtvi import (
    RedactingRTVIProcessor,
    redact_rtvi_message,
)
from apps.runtime.services.storage import transcript as transcript_module
from apps.runtime.services.storage.transcript import TranscriptWriter


@pytest.fixture
def enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PII_REDACTION_ENABLED", "true")
    monkeypatch.delenv("PII_REDACTION_ENTITIES", raising=False)


def _digits(chars: str, zero: int) -> str:
    return "".join(chr(zero + int(char)) if char.isdigit() else char for char in chars)


# --------------------------------------------------------------------------- #
# Digits (VE-122)
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("mail me at ravi.kumar@example.co.in please", "mail me at [REDACTED_TEXT] please"),
        ("my number is 9876543210.", "my number is [REDACTED_TEXT]."),
        ("call +91 98765 43210 now", "call [REDACTED_TEXT] now"),
        ("it is 9 8 7 6 5 4 3 2 1 0", "it is [REDACTED_TEXT]"),
        ("aadhaar 2345 6789 0124 hai", "aadhaar [REDACTED_TEXT] hai"),
        ("aadhaar 2345-6789-0124", "aadhaar [REDACTED_TEXT]"),
        ("aadhaar 234567890124", "aadhaar [REDACTED_TEXT]"),
        ("aadhaar 4 9 8 7 6 5 4 3 2 1 0 2", "aadhaar [REDACTED_TEXT]"),
        ("call 98765 43210", "call [REDACTED_TEXT]"),
        ("call 09876543210", "call [REDACTED_TEXT]"),
        ("card 3782 822463 10005 amex", "card [REDACTED_TEXT] amex"),
        ("PAN is ABCDE1234F", "PAN is [REDACTED_TEXT]"),
        ("card 4111 1111 1111 1111 expires soon", "card [REDACTED_TEXT] expires soon"),
        ("born on 19/06/1986 in Pune", "born on [REDACTED_TEXT] in Pune"),
        ("account 123456789012345 at the bank", "account [REDACTED_TEXT] at the bank"),
    ],
)
def test_redacts_each_entity(text: str, expected: str) -> None:
    assert redact_text(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "I have 3 acres and need 50 kg of seed",
        "the amount is 250000 rupees",
        "pin code 411001",
        "",
    ],
)
def test_leaves_ordinary_text_alone(text: str) -> None:
    assert redact_text(text) == text


# Separately spoken numbers must not merge into one identifier: redaction is
# irreversible, and on a price-information agent these numbers are the call.
@pytest.mark.parametrize(
    "text",
    [
        "आज का भाव 2400 2500 2600 रुपये है",
        "soybean 4200 4300 4400 4500",
        "rate 1800 1900 2000 tha",
        "500 600 700 quintal becha",
        "pichhle hafte 98 99 100 101 102 tha",
        "mandi mein 6200 6300 aur 6400",
    ],
)
def test_separate_numbers_are_not_merged(text: str) -> None:
    assert redact_text(text) == text


def test_aadhaar_grouping_needs_valid_checksum() -> None:
    # Right shape, wrong Verhoeff check digit: left alone when spaced ...
    assert redact_text("2345 6789 0123") == "2345 6789 0123"
    # ... and caught by the long-number catch-all when written together.
    assert redact_text("234567890123") == "[REDACTED_TEXT]"


def test_mixed_separators_are_not_one_identifier() -> None:
    assert redact_text("2345-6789 0124") == "2345-6789 0124"


def test_redacts_arabic_indic_digits() -> None:
    urdu = "".join(chr(0x06F0 + int(digit)) for digit in "9876543210")
    arabic = "".join(chr(0x0660 + int(digit)) for digit in "9876543210")
    assert redact_text(f"نمبر {urdu}") == "نمبر [REDACTED_TEXT]"
    assert redact_text(f"رقم {arabic}") == "رقم [REDACTED_TEXT]"


def test_redacts_devanagari_digits() -> None:
    number = "".join(chr(0x0966 + int(digit)) for digit in "9876543210")
    assert redact_text(f"number {number} ok") == "number [REDACTED_TEXT] ok"


def test_redacts_full_kannada_numeral_phone() -> None:
    # VE-221 "not fully tested": a full 10-digit number in Kannada numerals.
    assert redact_text(_digits("9 8 7 6 5 4 3 2 1 0", 0x0CE6)) == "[REDACTED_TEXT]"
    assert redact_text(_digits("9876543210", 0x0CE6)) == "[REDACTED_TEXT]"


def test_redacts_several_entities_in_one_line() -> None:
    text = "reach me on 9876543210 or a.b@example.com"
    assert redact_text(text) == "reach me on [REDACTED_TEXT] or [REDACTED_TEXT]"


def test_entity_subset_is_respected() -> None:
    text = "9876543210 and a.b@example.com"
    assert redact_text(text, ("EMAIL",)) == "9876543210 and [REDACTED_TEXT]"


# --------------------------------------------------------------------------- #
# VE-221 AC1: numbers the caller speaks, written as words by speech recognition
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # English, one digit at a time
        ("my mobile number is nine eight seven six five four three two one zero",
         "my mobile number is [REDACTED_TEXT]"),
        ("nine, eight, seven, six, five, four, three, two, one, zero", "[REDACTED_TEXT]"),
        ("double nine eight seven six five four three two one", "[REDACTED_TEXT]"),
        ("nine oh eight seven six five four three two one", "[REDACTED_TEXT]"),
        # English, in pairs
        ("ninety eight seventy six fifty four thirty two ten", "[REDACTED_TEXT]"),
        # Hindi
        ("मेरा नंबर नौ आठ सात छह पाँच चार तीन दो एक शून्य है", "मेरा नंबर [REDACTED_TEXT] है"),
        ("अट्ठानवे छिहत्तर चौवन बत्तीस दस", "[REDACTED_TEXT]"),
        # Kannada
        ("ನನ್ನ ನಂಬರ್ ಒಂಬತ್ತು ಎಂಟು ಏಳು ಆರು ಐದು ನಾಲ್ಕು ಮೂರು ಎರಡು ಒಂದು ಸೊನ್ನೆ",
         "ನನ್ನ ನಂಬರ್ [REDACTED_TEXT]"),
        ("ತೊಂಬತ್ತೆಂಟು ಎಪ್ಪತ್ತಾರು ಐವತ್ತನಾಲ್ಕು ಮೂವತ್ತೆರಡು ಹತ್ತು", "[REDACTED_TEXT]"),
        # Marathi
        ("नऊ आठ सात सहा पाच चार तीन दोन एक शून्य", "[REDACTED_TEXT]"),
        # PAN spelled out letter by letter ("a b c d e one two three four f")
        ("my PAN is a b c d e one two three four f", "my PAN is [REDACTED_TEXT]"),
        ("PAN ABCDE 1234 F", "PAN [REDACTED_TEXT]"),
        # Aadhaar and card read out as words (checksums still apply)
        ("two three four five six seven eight nine zero one two four", "[REDACTED_TEXT]"),
        ("four one one one one one one one one one one one one one one one", "[REDACTED_TEXT]"),
        # OTP
        ("my OTP is four five six seven", "my OTP is [REDACTED_TEXT]"),
        ("OTP 4 5 6 7 8 9", "OTP [REDACTED_TEXT]"),
        ("ओटीपी है 482910", "ओटीपी है [REDACTED_TEXT]"),
        # A landline or account number read out one digit at a time (7+ digits)
        ("two two five six seven eight nine one", "[REDACTED_TEXT]"),
    ],
)
def test_redacts_spoken_numbers(text: str, expected: str) -> None:
    assert redact_text(text) == expected


@pytest.mark.parametrize(
    ("text", "entity"),
    [
        ("my mobile number is nine eight seven six five four three two one zero", "PHONE"),
        ("ತೊಂಬತ್ತೆಂಟು ಎಪ್ಪತ್ತಾರು ಐವತ್ತನಾಲ್ಕು ಮೂವತ್ತೆರಡು ಹತ್ತು", "PHONE"),
        ("my PAN is a b c d e one two three four f", "PAN"),
        ("two three four five six seven eight nine zero one two four", "AADHAAR"),
        ("four one one one one one one one one one one one one one one one", "CARD"),
        ("my OTP is four five six seven", "OTP"),
        ("asha dot rao at example dot com", "EMAIL"),
        ("fifteen december twenty twenty one", "DOB"),
        ("two two five six seven eight nine one", "NUMBER"),
    ],
)
def test_spoken_forms_are_detected_as_the_right_type(text: str, entity: str) -> None:
    # Output never names the type, so check it by enabling only that type.
    assert "[REDACTED_TEXT]" in redact_text(text, (entity,))


def test_no_type_name_is_ever_written(enabled: None) -> None:
    text = (
        "phone 9876543210, aadhaar 2345 6789 0124, PAN ABCDE1234F, card 4111 1111 1111 1111, "
        "email a.b@example.com, DOB 15 December 2021, OTP 4567, account 123456789012345"
    )
    outputs = [
        redact_text(text),
        redact_text(text, mode="live"),
        redact_text(text, mode="log"),
        *redact_turns([("user", text)]),
    ]
    record = {"message": text}
    log_patcher(record)
    outputs.append(record["message"])
    message = redact_rtvi_message({"type": "user-transcription", "data": {"text": text}})
    outputs.append(message["data"]["text"])
    expected = (
        "phone [REDACTED_TEXT], aadhaar [REDACTED_TEXT], PAN [REDACTED_TEXT], "
        "card [REDACTED_TEXT], email [REDACTED_TEXT], DOB [REDACTED_TEXT], "
        "OTP [REDACTED_TEXT], account [REDACTED_TEXT]"
    )
    for output in outputs:
        assert output == expected
        assert re.findall(r"REDACTED_\w+", output) == ["REDACTED_TEXT"] * 8


@pytest.mark.parametrize(
    "text",
    [
        "the rate is twenty four hundred, twenty five hundred",
        "I need one or two bags",
        "I do it every day",
        "I am twenty five years old",
        "it costs five thousand rupees",
        "दो तीन दिन में आ जाएगा",
        "चौबीस सौ पच्चीस सौ",
        "twenty twenty one, twenty twenty two, twenty twenty three",
        "oh no, one second",
        "five six zero zero zero one",  # a pin code read out: six digits stay
    ],
)
def test_spoken_numbers_that_are_not_pii_stay(text: str) -> None:
    assert redact_text(text) == text


def test_normalise_maps_back_to_the_original_words() -> None:
    norm = normalise("call nine eight seven now")
    assert norm.text == "call 9 8 7 now"
    start, end = norm.span(norm.text.index("9"), norm.text.index("7") + 1)
    assert "call nine eight seven now"[start:end] == "nine eight seven"


@pytest.mark.parametrize(
    ("words", "digits"),
    [
        ("twenty twenty one", "2021"),
        ("nineteen eighty six", "1986"),
        ("two thousand and five", "2005"),
        ("twenty oh five", "2005"),
        ("दो हज़ार इक्कीस", "2021"),
        ("ಎರಡು ಸಾವಿರದ ಇಪ್ಪತ್ತೊಂದು", "2021"),
        ("ಇಪ್ಪತ್ಮೂರು", "23"),
        ("पाँच", "5"),
        ("पांच", "5"),
    ],
)
def test_number_words(words: str, digits: str) -> None:
    assert normalise(words).runs[0].digits == digits


# --------------------------------------------------------------------------- #
# VE-221 AC2: email written as words
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("asha dot rao at example dot com", "[REDACTED_TEXT]"),
        ("Your email is asha.rao@example.com, that is asha dot rao at example dot com.",
         "Your email is [REDACTED_TEXT], that is [REDACTED_TEXT]."),
        ("ravi at gmail dot com", "[REDACTED_TEXT]"),
        ("ravi123 at the rate yahoo dot co dot in", "[REDACTED_TEXT]"),
        ("r a v i at gmail dot com", "[REDACTED_TEXT]"),
        ("my email is kislaya at coss dot org dot in", "my email is [REDACTED_TEXT]"),
        ("asha.rao at example.com", "[REDACTED_TEXT]"),
    ],
)
def test_redacts_spoken_email(text: str, expected: str) -> None:
    assert redact_text(text) == expected


@pytest.mark.parametrize(
    "text",
    ["look at google dot com", "meet me at the office", "kislaya at coss dot org dot in"],
)
def test_spoken_web_addresses_are_not_emails(text: str) -> None:
    # Without "email" nearby, "name at domain dot org" could be a website.
    assert redact_text(text) == text


# --------------------------------------------------------------------------- #
# VE-221 AC3: dates of birth with month names
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Your date of birth is 15 December 2021.", "Your date of birth is [REDACTED_TEXT]."),
        ("15-12-2021 ... 15 December 2021", "[REDACTED_TEXT] ... [REDACTED_TEXT]"),
        ("born 15th of December, 2021", "born [REDACTED_TEXT]"),
        ("December 15, 2021", "[REDACTED_TEXT]"),
        ("15-Dec-2021", "[REDACTED_TEXT]"),
        ("my date of birth is fifteen twelve twenty twenty one", "my date of birth is [REDACTED_TEXT]"),
        ("fifteen december twenty twenty one", "[REDACTED_TEXT]"),
        ("the fifteenth of December, two thousand and five", "the [REDACTED_TEXT]"),
        ("पंद्रह दिसंबर दो हज़ार इक्कीस", "[REDACTED_TEXT]"),
        ("जन्म तिथि 15 दिसंबर 2021", "जन्म तिथि [REDACTED_TEXT]"),
        ("ಹದಿನೈದು ಡಿಸೆಂಬರ್ ಎರಡು ಸಾವಿರದ ಇಪ್ಪತ್ತೊಂದು", "[REDACTED_TEXT]"),
        (_digits("೧೫ ಡಿಸೆಂಬರ್ 2021", 0x0CE6), "[REDACTED_TEXT]"),
    ],
)
def test_redacts_dates_with_month_names(text: str, expected: str) -> None:
    assert redact_text(text) == expected


@pytest.mark.parametrize("text", ["the year 2026", "in December 2021", "15 maybe 2021", "may 15"])
def test_dates_without_a_full_date_stay(text: str) -> None:
    assert redact_text(text) == text


# --------------------------------------------------------------------------- #
# VE-221 AC4: numbers said in parts
# --------------------------------------------------------------------------- #


def test_partial_number_in_kannada_numerals() -> None:
    # The agent repeated only 8 of the 10 digits, in Kannada numerals.
    assert redact_text("೭ ೬ ೫ ೪ ೩ ೨ ೧ ೦") == "[REDACTED_TEXT]"


def test_number_split_over_two_turns() -> None:
    turns = [
        ("assistant", "Please tell me your mobile number."),
        ("user", "nine eight seven six"),
        ("user", "five four three two one zero"),
    ]
    assert redact_turns(turns) == [turns[0][1], "[REDACTED_TEXT]", "[REDACTED_TEXT]"]
    # Recognised as one phone number, not as two loose numbers.
    assert redact_turns(turns, ("PHONE",))[1:] == ["[REDACTED_TEXT]", "[REDACTED_TEXT]"]


def test_number_split_with_the_agent_speaking_in_between() -> None:
    turns = [
        ("user", "ಒಂಬತ್ತು ಎಂಟು ಏಳು ಆರು"),
        ("assistant", "ಹೌದು, ಮುಂದುವರಿಸಿ"),
        ("user", "ಐದು ನಾಲ್ಕು ಮೂರು ಎರಡು ಒಂದು ಸೊನ್ನೆ"),
    ]
    assert redact_turns(turns) == ["[REDACTED_TEXT]", turns[1][1], "[REDACTED_TEXT]"]


def test_repeat_of_part_of_a_split_number() -> None:
    turns = [
        ("user", "ಒಂಬತ್ತು ಎಂಟು"),
        ("user", "ಏಳು ಆರು ಐದು ನಾಲ್ಕು ಮೂರು ಎರಡು ಒಂದು ಸೊನ್ನೆ"),
        ("assistant", "ನಿಮ್ಮ ಸಂಖ್ಯೆ ೭ ೬ ೫ ೪ ೩ ೨ ೧ ೦, ಸರಿಯೇ?"),
        ("assistant", "ಕೊನೆಯ ಅಂಕೆಗಳು ೪ ೩ ೨ ೧ ೦"),
    ]
    # Only PHONE enabled: the partial repeats are known to belong to the phone.
    assert redact_turns(turns, ("PHONE",))[2:] == [
        "ನಿಮ್ಮ ಸಂಖ್ಯೆ [REDACTED_TEXT], ಸರಿಯೇ?",
        "ಕೊನೆಯ ಅಂಕೆಗಳು [REDACTED_TEXT]",
    ]


def test_aadhaar_said_in_three_parts() -> None:
    turns = [("user", "2345"), ("user", "6789"), ("user", "0124")]
    assert redact_turns(turns, ("AADHAAR",)) == ["[REDACTED_TEXT]"] * 3


def test_part_of_a_number_given_in_full_elsewhere_in_the_call() -> None:
    turns = [
        ("user", "my number is 9876543210"),
        ("assistant", "I have noted the number ending 76543210."),
        ("assistant", "So that is 4 3 2 1 0, correct?"),
        ("user", "yes, five four three two one zero"),
    ]
    # Only PHONE enabled: each part is known to belong to the phone given first.
    assert redact_turns(turns, ("PHONE",)) == [
        "my number is [REDACTED_TEXT]",
        "I have noted the number ending [REDACTED_TEXT].",
        "So that is [REDACTED_TEXT], correct?",
        "yes, [REDACTED_TEXT]",
    ]


def test_a_price_inside_a_known_number_stays() -> None:
    turns = [
        ("user", "my number is 9820012000"),
        ("assistant", "The price is 12000 rupees, or 200120 for the season."),
    ]
    assert redact_turns(turns)[1] == turns[1][1]


def test_otp_and_email_given_in_reply_to_the_agent() -> None:
    turns = [
        ("assistant", "Please tell me the OTP you received."),
        ("user", "four five six seven"),
        ("assistant", "What is your email address?"),
        ("user", "kislaya at coss dot org dot in"),
    ]
    assert redact_turns(turns)[1::2] == ["[REDACTED_TEXT]", "[REDACTED_TEXT]"]
    assert redact_turns(turns, ("OTP",))[1] == "[REDACTED_TEXT]"
    assert redact_turns(turns, ("EMAIL",))[3] == "[REDACTED_TEXT]"


def test_call_context_does_not_merge_unrelated_numbers() -> None:
    turns = [
        ("user", "I want 25 bags"),
        ("user", "the rate was 2400 2500 2600"),
        ("assistant", "The price today is 2400 rupees."),
    ]
    assert redact_turns(turns) == [text for _, text in turns]


def test_whole_call_kannada_split_number_and_partial_repeat() -> None:
    turns = [
        ("assistant", "ನಿಮ್ಮ ಮೊಬೈಲ್ ಸಂಖ್ಯೆ ಹೇಳಿ"),
        ("user", "ಒಂಬತ್ತು ಎಂಟು"),
        ("user", "ಏಳು ಆರು ಐದು ನಾಲ್ಕು ಮೂರು ಎರಡು ಒಂದು ಸೊನ್ನೆ"),
        ("assistant", "ನಿಮ್ಮ ಸಂಖ್ಯೆ ೭ ೬ ೫ ೪ ೩ ೨ ೧ ೦, ಸರಿಯೇ?"),
        ("assistant", "ನಿಮ್ಮ ಸಂಖ್ಯೆ 9876543210"),
    ]
    redacted = redact_turns(turns, ("PHONE",))
    assert redacted[1:3] == ["[REDACTED_TEXT]", "[REDACTED_TEXT]"]
    assert redacted[3] == "ನಿಮ್ಮ ಸಂಖ್ಯೆ [REDACTED_TEXT], ಸರಿಯೇ?"
    assert redacted[4] == "ನಿಮ್ಮ ಸಂಖ್ಯೆ [REDACTED_TEXT]"


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #


def test_enabled_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PII_REDACTION_ENABLED", raising=False)
    monkeypatch.delenv("PII_REDACTION_ENTITIES", raising=False)
    assert redact_if_enabled("my number is 9876543210") == "my number is [REDACTED_TEXT]"


def test_enabled_by_env(enabled: None) -> None:
    assert redact_if_enabled("my number is 9876543210") == "my number is [REDACTED_TEXT]"


def test_entities_env_limits_what_is_redacted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PII_REDACTION_ENABLED", "true")
    monkeypatch.setenv("PII_REDACTION_ENTITIES", "email, pan")
    text = "9876543210 a.b@example.com ABCDE1234F"
    assert redact_if_enabled(text) == "9876543210 [REDACTED_TEXT] [REDACTED_TEXT]"


# --------------------------------------------------------------------------- #
# Stored transcript
# --------------------------------------------------------------------------- #


def test_transcript_writer_redacts_content(enabled: None) -> None:
    writer = TranscriptWriter(org_id="org-1", call_id="call-1")
    writer.append("user", "2026-11-16T10:00:00+00:00", "my number is 9876543210")
    rendered = writer.render()
    assert "9876543210" not in rendered
    assert "[2026-11-16T10:00:00+00:00] user: my number is [REDACTED_TEXT]" in rendered


def test_transcript_writer_redacts_across_turns(enabled: None) -> None:
    writer = TranscriptWriter(org_id="org-1", call_id="call-1")
    writer.append("user", "t0", "nine eight seven six")
    writer.append("user", "t1", "five four three two one zero")
    rendered = writer.render()
    assert "nine" not in rendered and "eight" not in rendered
    assert rendered.count("[REDACTED_TEXT]") == 2


def test_transcript_writer_keeps_text_when_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PII_REDACTION_ENABLED", "false")
    writer = TranscriptWriter(org_id="org-1", call_id="call-1")
    writer.append("user", "t0", "my number is 9876543210")
    assert "user: my number is 9876543210" in writer.render()


@pytest.mark.asyncio
async def test_transcript_flush_uploads_redacted_text_and_drops_raw(
    enabled: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    upload = AsyncMock(return_value=True)
    monkeypatch.setattr(transcript_module, "save_and_link", upload)
    writer = TranscriptWriter(org_id="org-1", call_id="call-1")
    writer.append("user", "t0", "nine eight seven six")
    writer.append("user", "t1", "five four three two one zero")
    await writer.flush()
    data = upload.await_args.kwargs["data"].decode("utf-8")
    assert data.count("[REDACTED_TEXT]") == 2
    assert writer._lines == []
    await writer.flush()
    assert upload.await_count == 1


# --------------------------------------------------------------------------- #
# VE-221 AC5: logs and the browser test panel
# --------------------------------------------------------------------------- #


class _FakeAggregator:
    """Captures the handler registered through ``event_handler``."""

    def __init__(self) -> None:
        self.handlers: dict[str, object] = {}

    def event_handler(self, name: str):
        def register(fn):
            self.handlers[name] = fn
            return fn

        return register


@pytest.mark.asyncio
async def test_turn_logs_are_redacted(enabled: None) -> None:
    from loguru import logger

    user, assistant = _FakeAggregator(), _FakeAggregator()
    register_turn_logging_handlers(user, assistant, session_label="test")

    lines: list[str] = []
    sink = logger.add(lambda message: lines.append(str(message)), level="DEBUG")
    try:
        message = SimpleNamespace(timestamp="t0", content="call me on 9876543210")
        await user.handlers["on_user_turn_stopped"](None, None, message)
        partial = SimpleNamespace(timestamp="t1", content="nine eight seven six")
        await user.handlers["on_user_turn_stopped"](None, None, partial)
        reply = SimpleNamespace(timestamp="t2", content="noted 9876543210", interrupted=False)
        await assistant.handlers["on_assistant_turn_stopped"](None, reply)
    finally:
        logger.remove(sink)

    joined = "".join(lines)
    assert "9876543210" not in joined and "nine seven" not in joined
    assert joined.count("[REDACTED_TEXT]") == 3


def test_log_patcher_redacts_any_log_line(enabled: None) -> None:
    record = {"message": "Generating TTS [Your number is 9876543210 and DOB 15 December 2021]"}
    log_patcher(record)
    assert record["message"] == "Generating TTS [Your number is [REDACTED_TEXT] and DOB [REDACTED_TEXT]]"


def test_log_patcher_keeps_ids_traceable(enabled: None) -> None:
    message = (
        "Linked call_id=3f2b9c1e-7a4d-4e8b-9c21-5d6e7f8a9b0c "
        "uri=minio://voicera-calls/6744a1b2c3d4e5f601234567/x sample_rate=16000"
    )
    record = {"message": message}
    log_patcher(record)
    assert record["message"] == message


def test_log_patcher_still_redacts_emails_and_phones_next_to_ids(enabled: None) -> None:
    record = {"message": "call_id=6744a1b2c3d4e5f601234567 from=+919876543210 user=ravi9876543210@gmail.com"}
    log_patcher(record)
    assert record["message"] == "call_id=6744a1b2c3d4e5f601234567 from=[REDACTED_TEXT] user=[REDACTED_TEXT]"


def test_log_patcher_is_off_when_redaction_is_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PII_REDACTION_ENABLED", "false")
    record = {"message": "user: 9876543210"}
    log_patcher(record)
    assert record["message"] == "user: 9876543210"


def test_rtvi_user_transcription_is_redacted(enabled: None) -> None:
    message = {
        "label": "rtvi-ai",
        "type": "user-transcription",
        "data": {"text": "nine eight seven six", "user_id": "", "timestamp": "t", "final": False},
    }
    assert redact_rtvi_message(message)["data"]["text"] == "[REDACTED_TEXT]"


def test_rtvi_bot_output_progress_is_redacted_consistently(enabled: None) -> None:
    text = "Your date of birth is 15-12-2021, 15 December 2021."
    cut = text.index("December")
    message = {
        "type": "bot-output",
        "data": {
            "text": text,
            "spoken_status": "in-progress",
            "spoken_progress": {"accumulated_text": text[:cut], "remaining_text": text[cut:]},
        },
    }
    data = redact_rtvi_message(message)["data"]
    assert data["text"] == "Your date of birth is [REDACTED_TEXT], [REDACTED_TEXT]."
    spoken = data["spoken_progress"]["accumulated_text"]
    assert spoken == "Your date of birth is [REDACTED_TEXT], [REDACTED_TEXT]"
    assert data["text"].startswith(spoken)
    assert data["spoken_progress"]["remaining_text"] == "."


def test_progress_split_inside_a_number(enabled: None) -> None:
    text = "Your number is 9876543210, right?"
    assert redact_progress_if_enabled(text, "Your number is 98765", "43210, right?") == (
        "Your number is [REDACTED_TEXT], right?",
        "Your number is [REDACTED_TEXT]",
        ", right?",
    )


@pytest.mark.parametrize("kind", ["bot-llm-text", "bot-tts-text", "bot-transcription"])
def test_rtvi_streamed_text_is_not_sent(enabled: None, kind: str) -> None:
    assert redact_rtvi_message({"type": kind, "data": {"text": "9876"}}) is None


def test_rtvi_messages_pass_through_when_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PII_REDACTION_ENABLED", "false")
    message = {"type": "bot-llm-text", "data": {"text": "9876543210"}}
    assert redact_rtvi_message(message) == message


@pytest.mark.asyncio
async def test_redacting_rtvi_processor_pushes_redacted_frames(enabled: None) -> None:
    from pipecat.processors.frameworks.rtvi import models as RTVI

    processor = RedactingRTVIProcessor()
    processor.push_frame = AsyncMock()  # type: ignore[method-assign]
    await processor.push_transport_message(
        RTVI.BotTTSTextMessage(data=RTVI.TextMessageData(text="nine"))
    )
    processor.push_frame.assert_not_awaited()
    await processor.push_transport_message(
        RTVI.UserTranscriptionMessage(
            data=RTVI.UserTranscriptionMessageData(
                text="my number is 9876543210", user_id="", timestamp="t", final=True
            )
        )
    )
    frame = processor.push_frame.await_args.args[0]
    assert frame.message["data"]["text"] == "my number is [REDACTED_TEXT]"


# --------------------------------------------------------------------------- #
# PR #270 review follow-ups: typed groupings, quantities, tracebacks, joins
# --------------------------------------------------------------------------- #

_ALL_MODES = ("stored", "live", "log")


@pytest.mark.parametrize(
    "text",
    [
        "9,876,543,210",
        "9, 8, 7, 6, 5, 4, 3, 2, 1, 0",
        "98, 76, 54, 32, 10",
        "987 654 3210",
        "987-654-3210",
        "9876 543 210",
        "98 76 54 32 10",
        "91 98 76 54 32 10",
    ],
)
@pytest.mark.parametrize("mode", _ALL_MODES)
def test_typed_phone_groupings_are_redacted_in_every_mode(text: str, mode: str) -> None:
    assert redact_text(f"call me on {text} please", mode=mode) == "call me on [REDACTED_TEXT] please"


@pytest.mark.parametrize("mode", _ALL_MODES)
def test_unusual_grouping_needs_a_phone_hint(mode: str) -> None:
    assert redact_text("my number is 9876 54 3210", mode=mode) == "my number is [REDACTED_TEXT]"
    assert redact_text("my mobile 98,76,54,3210", mode=mode) == "my mobile [REDACTED_TEXT]"
    assert redact_text("lot 9876 54 3210", mode=mode) == "lot 9876 54 3210"


@pytest.mark.parametrize(
    "text",
    [
        "two thousand four hundred rupees",
        "दो हज़ार चार सौ रुपये",
        "पांच छह सात आठ नौ दस किलो",
        "ಎರಡು ಸಾವಿರ ನಾಲ್ಕು ನೂರು ರೂಪಾಯಿ",
        "five six seven eight quintal",
        "Rs nine eight seven six",
        "₹ 123456789",
        "123456789 rupees",
        "rate 1200, 1500, 1800 rupees",
        "5,000 rupees",
        "1,50,000",
        "twenty twenty five season",
        "the price is two thousand four hundred",
    ],
)
@pytest.mark.parametrize("mode", _ALL_MODES)
def test_prices_quantities_and_years_are_kept(text: str, mode: str) -> None:
    assert redact_text(text, mode=mode) == text


def test_spoken_and_typed_digits_one_by_one_agree() -> None:
    for text in ("one, two, three, four", "1, 2, 3, 4", "nine eight seven six"):
        assert redact_text(text) == text
        assert redact_text(text, mode="live") == "[REDACTED_TEXT]"


def test_quantity_words_do_not_become_digits() -> None:
    assert normalise("two thousand four hundred rupees").text == "two thousand four hundred rupees"
    assert normalise("दो हज़ार चार सौ रुपये").text == "दो हज़ार चार सौ रुपये"
    assert normalise("nine eight seven six").text == "9 8 7 6"


def test_live_strict_rule_only_for_digits_read_one_by_one() -> None:
    assert redact_text("ninety eight seventy six", mode="live") == "ninety eight seventy six"
    assert redact_text("the twenty twenty five season", mode="live") == "the twenty twenty five season"
    assert redact_text("code nine eight seven six", mode="live") == "code [REDACTED_TEXT]"


def test_log_patcher_redacts_exception_text(enabled: None) -> None:
    from loguru import logger

    lines: list[str] = []
    sink = logger.add(lines.append, format="{message}\n{exception}", diagnose=True, backtrace=True)
    logger.configure(patcher=log_patcher)

    def check(phone: str) -> None:
        raise ValueError(f"invalid number {phone}")

    try:
        try:
            check("9876543210")
        except ValueError:
            logger.exception("lookup failed for 9876543210")
    finally:
        logger.remove(sink)
        logger.configure(patcher=lambda record: None)

    joined = "".join(lines)
    assert "9876543210" not in joined
    assert "ValueError: invalid number [REDACTED_TEXT]" in joined
    assert "lookup failed for [REDACTED_TEXT]" in joined


def test_log_patcher_never_keeps_an_unredacted_exception(enabled: None, monkeypatch: pytest.MonkeyPatch) -> None:
    from apps.runtime.services.privacy import redaction

    def broken(*args: object, **kwargs: object) -> str:
        raise RuntimeError("boom")

    monkeypatch.setattr(redaction, "redact_text", broken)
    try:
        raise ValueError("9876543210")
    except ValueError as exc:
        record = {"message": "x", "exception": (type(exc), exc, exc.__traceback__)}
    log_patcher(record)
    assert record == {"message": "[REDACTION_FAILED]", "exception": None}


def test_number_typed_in_groups_is_joined_across_turns() -> None:
    assert redact_turns([("user", "mera number 98"), ("user", "76 54 32 10")]) == [
        "mera number [REDACTED_TEXT]",
        "[REDACTED_TEXT]",
    ]
    assert redact_turns(
        [("assistant", "What is your phone number?"), ("user", "98765"), ("user", "432 10")]
    ) == ["What is your phone number?", "[REDACTED_TEXT]", "[REDACTED_TEXT]"]


def test_grouped_typed_numbers_need_a_phone_hint_to_join() -> None:
    turns = [("user", "price 98"), ("user", "76 54 32 10")]
    assert redact_turns(turns) == ["price 98", "76 54 32 10"]
    # Single typed numbers join without a hint, as before.
    assert redact_turns([("user", "98765"), ("user", "43210")]) == ["[REDACTED_TEXT]", "[REDACTED_TEXT]"]


# --------------------------------------------------------------------------- #
# VE-221 retest (03 Dec 2026): English number words in Devanagari and Kannada
# script, and emails whose "at" the speech recognition dropped.
# Every number, name and address below is made up.
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # What the speech recognition wrote on the Hindi call, digit by digit
        ("मेरा नंबर है नाइन एट सेवन सिक्स फाइव फोर थ्री टू वन जीरो",
         "मेरा नंबर है [REDACTED_TEXT]"),
        ("नाइन एट सेवन सिक्स डबल फाइव फोर थ्री टू वन", "[REDACTED_TEXT]"),
        ("नाइन ओ एट सेवन सिक्स फाइव फोर थ्री टू वन", "[REDACTED_TEXT]"),
        # In pairs
        ("नाइंटी एट सेवंटी सिक्स फिफ्टी फोर थर्टी टू टेन", "[REDACTED_TEXT]"),
        # Marathi spellings
        ("माझा नंबर नाईन एट सेव्हन सिक्स फाइव्ह फोर थ्री टू वन झिरो", "माझा नंबर [REDACTED_TEXT]"),
        # Kannada script
        ("ನನ್ನ ನಂಬರ್ ನೈನ್ ಎಯ್ಟ್ ಸೆವೆನ್ ಸಿಕ್ಸ್ ಫೈವ್ ಫೋರ್ ತ್ರೀ ಟೂ ವನ್ ಜೀರೋ",
         "ನನ್ನ ನಂಬರ್ [REDACTED_TEXT]"),
        ("ನೈಂಟಿ ಎಯ್ಟ್ ಸೆವೆಂಟಿ ಸಿಕ್ಸ್ ಫಿಫ್ಟಿ ಫೋರ್ ಥರ್ಟಿ ಟೂ ಟೆನ್", "[REDACTED_TEXT]"),
        # Aadhaar (Verhoeff still applies)
        ("मेरा आधार टू थ्री फोर फाइव सिक्स सेवन एट नाइन जीरो वन टू फोर है",
         "मेरा आधार [REDACTED_TEXT] है"),
        # Date of birth: numbers, a month name, an English month in Devanagari
        ("मेरी डेट ऑफ बर्थ है फिफ्टीन ट्वेल्व ट्वेंटी ट्वेंटी वन", "मेरी डेट ऑफ बर्थ है [REDACTED_TEXT]"),
        ("मेरी डेट ऑफ बर्थ है फिफ्टीन दिसंबर ट्वेंटी ट्वेंटी वन", "मेरी डेट ऑफ बर्थ है [REDACTED_TEXT]"),
        ("फिफ्टीन डिसेम्बर टू थाउज़ेंड ट्वेंटी वन", "[REDACTED_TEXT]"),
        ("ಫಿಫ್ಟೀನ್ ಡಿಸೆಂಬರ್ ಟ್ವೆಂಟಿ ಟ್ವೆಂಟಿ ವನ್", "[REDACTED_TEXT]"),
        # OTP said right after the word
        ("ओटीपी है फोर टू सिक्स सेवन", "ओटीपी है [REDACTED_TEXT]"),
        # "एट" as the last digit, before the end of the sentence
        ("नंबर है नाइन एट सेवन सिक्स फाइव फोर थ्री टू वन एट. धन्यवाद", "नंबर है [REDACTED_TEXT]. धन्यवाद"),
    ],
)
@pytest.mark.parametrize("mode", _ALL_MODES)
def test_english_number_words_in_indic_script(text: str, expected: str, mode: str) -> None:
    assert redact_text(text, mode=mode) == expected


@pytest.mark.parametrize(
    ("words", "digits"),
    [
        ("सिक्स सेवन फ़ोर जीरो", "6740"),
        ("डबल टू", "22"),
        ("ट्वेंटी ट्वेंटी वन", "2021"),
        ("टू थाउज़ेंड फाइव", "2005"),
        ("फिफ्टीन", "15"),
        ("सेवंटी सिक्स", "76"),
        ("ಟ್ವೆಂಟಿ ಟ್ವೆಂಟಿ ವನ್", "2021"),
        ("ನೈನ್ ಸೆವೆನ್", "97"),
    ],
)
def test_english_number_words_in_indic_script_read_as_digits(words: str, digits: str) -> None:
    assert normalise(words).runs[0].digits == digits


@pytest.mark.parametrize("letter", ["फ़", "फ़", "फ"])
def test_nukta_spellings_are_equivalent(letter: str) -> None:
    # फ़ as one character, as फ + nukta, or without the nukta.
    assert normalise(f"सिक्स सेवन {letter}ोर जीरो").text == "6 7 4 0"
    assert redact_text(f"फिफ्टीन {letter}ेब्रुअरी ट्वेंटी ट्वेंटी वन") == "[REDACTED_TEXT]"


def test_hindi_user_lines_from_the_retest_across_a_call() -> None:
    turns = [
        ("assistant", "कृपया अपना मोबाइल नंबर बताइए"),
        ("user", "नाइन एट सेवन सिक्स"),
        ("user", "फाइव फोर थ्री टू वन जीरो"),
        ("assistant", "कृपया अपनी जन्म तिथि बताइए"),
        ("user", "फिफ्टीन ट्वेल्व ट्वेंटी ट्वेंटी वन"),
        ("assistant", "कृपया अपना ओटीपी बताइए"),
        ("user", "फोर टू सिक्स सेवन"),
    ]
    assert redact_turns(turns) == [
        "कृपया अपना मोबाइल नंबर बताइए",
        "[REDACTED_TEXT]",
        "[REDACTED_TEXT]",
        "कृपया अपनी जन्म तिथि बताइए",
        "[REDACTED_TEXT]",
        "कृपया अपना ओटीपी बताइए",
        "[REDACTED_TEXT]",
    ]


def test_rtvi_user_transcription_in_devanagari_is_redacted(enabled: None) -> None:
    message = {"type": "user-transcription", "data": {"text": "नाइन एट सेवन सिक्स", "final": True}}
    assert redact_rtvi_message(message)["data"]["text"] == "[REDACTED_TEXT]"


@pytest.mark.parametrize(
    "text",
    [
        "दवा का सेवन दिन में दो बार करें",  # सेवन: intake
        "वन विभाग से संपर्क करें",  # वन: forest
        "थैंक यू फॉर कॉलिंग",  # फॉर: for
        "वेलकम टू वॉइसएरा",
        "मुझे टू व्हीलर लोन चाहिए",
        "नाइन टू फाइव जॉब है",
        "सेवन स्टार होटल में फाइव डेज़ रुके",
        "टू थाउज़ेंड फाइव हंड्रेड रुपीज़",
        "फाइव किलो चावल और टू लीटर तेल",
        "मैं ट्वेंटी फाइव इयर्स का हूं",
        "ट्वेंटी ट्वेंटी फाइव सीज़न में",
        "फ़ोर्टी परसेंट सब्सिडी मिलेगी",
        "ओ भाई, वन मिनट",
        "ಟೂ ವೀಲರ್ ಲೋನ್ ಬೇಕು",
        "ಫೈವ್ ಸ್ಟಾರ್ ಹೋಟೆಲ್",
    ],
)
@pytest.mark.parametrize("mode", _ALL_MODES)
def test_english_number_words_in_indic_script_that_are_not_pii_stay(text: str, mode: str) -> None:
    assert redact_text(text, mode=mode) == text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # "एट" is "at" here, not "eight"
        ("मेरा ईमेल है आशा डॉट राव एट एग्ज़ाम्पल डॉट कॉम", "मेरा ईमेल है [REDACTED_TEXT]"),
        ("आशा डॉट राव एट द रेट एग्ज़ाम्पल डॉट कॉम", "[REDACTED_TEXT]"),
        ("रवि एट जीमेल डॉट कॉम", "[REDACTED_TEXT]"),
        ("ರವಿ ಅಟ್ ಜೀಮೇಲ್ ಡಾಟ್ ಕಾಮ್", "[REDACTED_TEXT]"),
        # Digits in the name are read as digits; "एट" before the domain stays "at"
        ("मेरा ईमेल रवि वन टू थ्री एट जीमेल डॉट कॉम है", "मेरा ईमेल रवि [REDACTED_TEXT] है"),
    ],
)
def test_spoken_email_in_devanagari_and_kannada(text: str, expected: str) -> None:
    assert redact_text(text) == expected


def test_at_before_an_email_domain_is_not_eight() -> None:
    assert normalise("आशा एट जीमेल डॉट कॉम").text == "आशा एट जीमेल डॉट कॉम"
    assert normalise("आशा एट द रेट जीमेल डॉट कॉम").text == "आशा एट द रेट जीमेल डॉट कॉम"
    assert normalise("नाइन एट सेवन").text == "9 8 7"


@pytest.mark.parametrize(
    ("turns", "expected"),
    [
        # The speech recognition dropped "at"; the agent had asked for the email.
        ([("assistant", "अपनी ईमेल आईडी बताइए"), ("user", "आशा डॉट राव एग्ज़ाम्पल डॉट कॉम")],
         ["अपनी ईमेल आईडी बताइए", "[REDACTED_TEXT]"]),
        ([("assistant", "What is your email?"), ("user", "asha dot rao example dot com")],
         ["What is your email?", "[REDACTED_TEXT]"]),
        ([("assistant", "What is your email?"), ("user", "it is ravi123 example dot co dot in")],
         ["What is your email?", "it is [REDACTED_TEXT]"]),
        ([("assistant", "अपना ईमेल बताइए"), ("user", "रवि जीमेल डॉट कॉम")],
         ["अपना ईमेल बताइए", "[REDACTED_TEXT]"]),
        ([("assistant", "Your email please"), ("user", "r a v i gmail dot com")],
         ["Your email please", "[REDACTED_TEXT]"]),
    ],
)
def test_email_with_at_dropped_by_speech_recognition(
    turns: list[tuple[str, str]], expected: list[str]
) -> None:
    assert redact_turns(turns) == expected


@pytest.mark.parametrize(
    "text",
    [
        # No "email" nearby: could be a website
        "asha dot rao example dot com",
        "आशा डॉट राव एग्ज़ाम्पल डॉट कॉम",
        "visit voicera dot world for details",
        "मैं जीमेल डॉट कॉम यूज़ करता हूं",
        # "email" nearby, but a plain word and a website, not a name and a domain
        "email us or visit voicera dot world",
        "मेरी ईमेल हमारी वेबसाइट वॉइसएरा डॉट वर्ल्ड पर है",
    ],
)
def test_email_shape_without_at_needs_an_email_hint_and_a_name(text: str) -> None:
    assert redact_text(text) == text


# --------------------------------------------------------------------------- #
# PR #301 review: speed of the no-"at" email pattern
# --------------------------------------------------------------------------- #

_KANNADA_MANDI = (
    "ಇಂದು ಹುಬ್ಬಳ್ಳಿ ಮಾರುಕಟ್ಟೆಯಲ್ಲಿ ಈರುಳ್ಳಿ ಕ್ವಿಂಟಾಲ್‌ಗೆ ಎರಡು ಸಾವಿರ ನಾಲ್ಕು ನೂರು ರೂಪಾಯಿ, "
    "ಟೊಮೆಟೊ ಕ್ವಿಂಟಾಲ್‌ಗೆ ಒಂದು ಸಾವಿರ ಎಂಟು ನೂರು ರೂಪಾಯಿ ಇದೆ. "
)


def _best_ms(text: str, mode: str, runs: int = 5) -> float:
    import time

    redact_text(text, mode=mode)  # warm up
    best = float("inf")
    for _ in range(runs):
        start = time.perf_counter()
        redact_text(text, mode=mode)
        best = min(best, (time.perf_counter() - start) * 1000)
    return best


@pytest.mark.parametrize(
    "text",
    [
        (_KANNADA_MANDI * 20)[:1040],
        ("my email is " + _KANNADA_MANDI * 20)[:1000] + " asha dot rao gmail dot com",
    ],
    ids=["kannada-1040", "kannada-email-hint-and-ending"],
)
@pytest.mark.parametrize("mode", ("live", "log"))
def test_long_indic_text_redacts_quickly(text: str, mode: str) -> None:
    # Before the fix: about 90-140 ms per call. Now about 2 ms; the bound leaves
    # room for slow CI machines while still catching a regression.
    assert _best_ms(text, mode) < 40


def test_no_at_email_search_needs_the_email_hint_and_an_ending() -> None:
    from apps.runtime.services.privacy.redaction import _may_be_email_no_at

    assert not _may_be_email_no_at("asha dot rao gmail dot com", set())
    assert not _may_be_email_no_at("please tell me your email address", {"EMAIL"})
    assert _may_be_email_no_at("asha dot rao gmail dot com", {"EMAIL"})
    assert _may_be_email_no_at("ಆಶಾ ಡಾಟ್ ರಾವ್ ಜಿಮೇಲ್ ಡಾಟ್ ಕಾಮ್", {"EMAIL"})


def test_no_at_email_is_still_redacted_after_the_speed_fix() -> None:
    assert redact_text("my email is asha dot rao gmail dot com", mode="log") == "my email is [REDACTED_TEXT]"
    assert redact_turns([("assistant", "What is your email?"), ("user", "asha dot rao gmail dot com")]) == [
        "What is your email?",
        "[REDACTED_TEXT]",
    ]
    assert redact_text("visit voicera dot world", mode="log") == "visit voicera dot world"
