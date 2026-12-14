"""Every agent speaks as a woman, in every language: the translated lines
(greeting, notice, call phrases) and the examples the agents are given."""

from __future__ import annotations

import json

import pytest

from app.services import try_agent
from app.services.demo import builder, kb
from apps.runtime.services.pipecat.voice_rule import EXAMPLES, MARKER

EXAMPLES_FILE = builder.PROMPTS / "gender_examples.json"


def test_every_offered_language_has_examples():
    data = json.loads(EXAMPLES_FILE.read_text(encoding="utf-8"))["languages"]
    assert {name for _code, name, _native in builder.LANGUAGES} <= set(data)


def test_the_runtime_copy_matches_the_examples_file():
    data = json.loads(EXAMPLES_FILE.read_text(encoding="utf-8"))["languages"]
    codes = {code: name for code, name, _native in builder.LANGUAGES}
    assert set(EXAMPLES) == set(codes)
    for code, (name, say, never) in EXAMPLES.items():
        assert name == codes[code]
        assert (say, never) == (data[name]["say"], data[name]["never"]), code


@pytest.mark.asyncio
@pytest.mark.parametrize("code", [c for c, _n, _x in builder.LANGUAGES if c != "en"])
async def test_translations_are_told_the_speaker_is_a_woman(monkeypatch, code):
    seen: list[str] = []

    async def fake_complete(prompt: str, *args, **kwargs) -> str:
        seen.append(prompt)
        return "1. ok\n2. ok"

    monkeypatch.setattr(try_agent, "_complete", fake_complete)
    await try_agent._translate_lines(code, ["Hello, I can help you.", "One moment, let me check."])
    name = try_agent.language_name(code)
    prompt = seen[0]
    assert "The speaker is a woman." in prompt
    assert f"use the feminine forms of {name}" in prompt
    assert builder.gender_examples(name) in prompt  # this language's say / never-say lines


def test_builder_agents_carry_the_rule_so_the_runtime_adds_nothing():
    snap = kb._bundled()
    for code, _name, _native in builder.LANGUAGES:
        config = builder.assemble(snap, {"template_id": "T-ANSWER", "sector_id": "S-HEALTH", "language": code})
        _, state_text = builder.initial_state_text(snap, config, "Hello.")
        assert MARKER in builder.system_prompt(snap, config, "Hello.", state_text), code
