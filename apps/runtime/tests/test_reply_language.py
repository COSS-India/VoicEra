"""The agent's language selection reaches the LLM, with the script to write in."""

from __future__ import annotations

import inspect

import pytest

from apps.providers.adapters.bodhan.catalog import STT_CAPABILITIES, STT_MODEL
from apps.providers.languages import LANGUAGES
from apps.runtime.services.pipecat import factory
from apps.runtime.services.pipecat.reply_language import (
    SCRIPTS,
    reply_language_rule,
    with_reply_language,
)


def _agent(primary: str, *secondary: str) -> dict:
    return {"config": {"language": {"primary": primary, "secondary": list(secondary)}}}


@pytest.mark.parametrize(
    ("code", "name", "script"),
    [
        ("hi", "Hindi", "Devanagari"),
        ("mr", "Marathi", "Devanagari"),
        ("kn", "Kannada", "Kannada"),
        ("ta", "Tamil", "Tamil"),
        ("gu", "Gujarati", "Gujarati"),
        ("ml", "Malayalam", "Malayalam"),
        ("pa", "Punjabi", "Gurmukhi"),
        ("od", "Odia", "Odia"),
        ("ur", "Urdu", "Perso-Arabic"),
    ],
)
def test_one_language(code, name, script):
    rule = reply_language_rule(_agent(code))
    assert f"Speak {name} for the whole call." in rule
    assert f"{name} in {script} script" in rule
    assert "Never write an Indian language in English (Latin) letters" in rule
    assert "not repeat it in brackets" in rule


def test_several_languages():
    rule = reply_language_rule(_agent("ta", "hi", "en-GB", "en"))
    assert "Start the call in Tamil. Change to Hindi or English only" in rule
    assert "Tamil in Tamil script; Hindi in Devanagari script; English in Latin script" in rule


def test_english_only_needs_no_script():
    assert reply_language_rule(_agent("en-US")) == "# Language\nSpeak English for the whole call."


def test_multilingual_follows_the_caller():
    assert "language the caller speaks" in reply_language_rule(_agent("multi"))


def test_every_language_has_a_script():
    indian = {c for c in LANGUAGES if c != "multi" and not c.startswith("en-")}
    assert indian == set(SCRIPTS)
    assert set(STT_CAPABILITIES[STT_MODEL]["languages"].values()) <= set(SCRIPTS)


def test_rule_follows_the_prompt():
    prompt = with_reply_language("You are Asha.", _agent("hi"))
    assert prompt.startswith("You are Asha.\n\n# Language\n")
    assert with_reply_language("You are Asha.", {}) == "You are Asha."
    assert with_reply_language("", _agent("hi")).startswith("# Language\n")


def test_calls_use_the_rule():
    source = inspect.getsource(factory.build_pipeline_components)
    assert source.index("with_reply_language(") < source.index("LLMContext(messages)")
