"""Every agent speaks as a woman: the rule added to a workspace agent's prompt."""

from __future__ import annotations

from apps.runtime.services.pipecat.voice_rule import EXAMPLES, MARKER, with_voice_rule


def _agent(primary, secondary=None):
    return {"config": {"language": {"primary": primary, "secondary": secondary or []}}}


def test_a_wizard_agent_gets_the_rule_and_its_language_examples():
    out = with_voice_rule("You are a helpful agent.", _agent("hi"))
    assert out.startswith("You are a helpful agent.\n\n# Voice\nYou are a woman.")
    assert MARKER in out
    assert "Hindi: say \"मैं आपकी मदद कर सकती हूँ। मैं समझ गई।\"" in out
    assert "never \"कर सकता हूँ, समझ गया, बोल रहा हूँ\"" in out


def test_every_language_has_examples_and_gets_them():
    assert set(EXAMPLES) == {"kn", "hi", "en", "mr", "ta", "te", "bn", "gu", "ml", "pa", "od", "as"}
    for code, (name, say, _never) in EXAMPLES.items():
        out = with_voice_rule("Help callers.", _agent(code))
        assert f"{name}: say \"{say}\"" in out, code


def test_secondary_languages_and_code_spellings():
    out = with_voice_rule("Help.", _agent("hi-IN", ["pa", "or", "hi", "xx"]))
    assert "Hindi: say" in out and "Punjabi: say" in out and "Odia: say" in out
    assert out.count("Hindi: say") == 1  # listed once
    assert "xx" not in out  # an unknown language just gets the general rule


def test_the_builder_agents_already_have_it_so_nothing_is_added():
    builder_prompt = "- You are a woman. Always use feminine forms when you speak about yourself. Address..."
    assert with_voice_rule(builder_prompt, _agent("hi")) == builder_prompt
    once = with_voice_rule("Help.", _agent("hi"))
    assert with_voice_rule(once, _agent("hi")) == once  # never added twice


def test_no_prompt_or_no_language_still_gets_the_rule():
    assert with_voice_rule("", _agent("mr")).startswith("# Voice\nYou are a woman.")
    out = with_voice_rule("Help.", {"config": {}})
    assert out.endswith("never assume their gender.")
