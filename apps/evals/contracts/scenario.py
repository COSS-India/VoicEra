"""Scenario: what the eval agent says, when, and what the target must do."""

from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from apps.evals.contracts.common import (
    SCHEMA_VERSION,
    CallerMode,
    ConditionTag,
    ContractModel,
    Severity,
)


class AtTime(ContractModel):
    """Start the turn at a fixed time."""

    at_s: float = Field(ge=0)
    """Seconds from call start."""


class DuringBotSpeech(ContractModel):
    """Start the turn while the bot is speaking."""

    during_bot_speech_offset_s: float = Field(ge=0)
    """Seconds after the bot starts speaking."""


class ScenarioTurn(ContractModel):
    """One thing the eval agent does. Give ``audio`` or ``text``, not both."""

    audio: str | None = None
    """Path of a pre-recorded clip."""
    text: str | None = None
    """Spoken by the eval agent's TTS (S1-R12)."""
    known_text: str | None = None
    """What the clip says. Required with ``audio``."""
    start: Literal["after_bot_stops"] | AtTime | DuringBotSpeech
    behaviour: (
        Literal[
            "repeat_previous", "hello_after_silence", "talk_over", "hang_up_mid_answer"
        ]
        | None
    ) = None
    expect: dict[str, float] = Field(default_factory=dict)
    """Expected measures, e.g. ``{bot_speaks_within_s: 3}``."""

    @model_validator(mode="after")
    def _audio_or_text(self) -> Self:
        given = [v for v in (self.audio, self.text) if v is not None]
        if len(given) > 1:
            raise ValueError("a turn takes audio or text, not both")
        if self.behaviour in (None, "talk_over") and not given:
            raise ValueError(
                "a turn needs exactly one of audio and text "
                "(unless its behaviour is repeat_previous, hello_after_silence "
                "or hang_up_mid_answer)"
            )
        return self

    @model_validator(mode="after")
    def _audio_has_known_text(self) -> Self:
        if self.audio is not None and self.known_text is None:
            raise ValueError("a turn with audio needs known_text")
        return self


_NonBlankStr = Annotated[str, Field(pattern=r"\S")]


class Brief(ContractModel):
    """Who a simulated caller is and what they want, in any domain (S1-R15, S1-R16)."""

    role: _NonBlankStr
    """Who the caller is, e.g. ``savings account holder``."""
    facts: dict[_NonBlankStr, _NonBlankStr] = Field(default_factory=dict)
    """What the caller knows, by name. Any domain: only the scenario names it."""
    problem: str
    style: str
    goal: str
    end_rule: str
    source_passage_id: str


class ExpectedAnswer(ContractModel):
    """What a correct answer says (S8-R1)."""

    topic: str
    subject: str | None = None
    """Set when the answer must be about one thing, e.g. one product or one scheme."""
    must_contain: list[str]
    must_not_contain: list[str]
    source_passage_id: str


class RuleSpec(ContractModel):
    """A pass or fail limit on one measure (S6-R4)."""

    id: str
    measure: str
    limit: float
    severity: Severity


class Scenario(ContractModel):
    """One test: a scripted or simulated caller, and what the target must do."""

    schema_version: str = SCHEMA_VERSION
    id: str
    version: int = Field(ge=1)
    description: str
    language: Literal["mr"]
    caller_mode: CallerMode
    tags: list[str]
    condition: ConditionTag = "clean"
    repeat: int = Field(default=1, ge=1)
    max_duration_s: float = Field(default=180, gt=0)
    turns: list[ScenarioTurn] = Field(default_factory=list)
    brief: Brief | None = None
    expected_answer: ExpectedAnswer
    """Required (S8-R1)."""
    rules: list[RuleSpec]

    @model_validator(mode="after")
    def _mode_matches_content(self) -> Self:
        scripted = self.caller_mode == "scripted"
        if (bool(self.turns), self.brief is not None) != (scripted, not scripted):
            raise ValueError(
                "a scripted scenario needs at least one turn and no brief; "
                "a simulated_caller scenario needs a brief and no turns"
            )
        return self

    @model_validator(mode="after")
    def _first_turn_has_a_previous(self) -> Self:
        if self.turns and self.turns[0].behaviour == "repeat_previous":
            raise ValueError("the first turn cannot be repeat_previous")
        return self

    @model_validator(mode="after")
    def _rule_ids_are_unique(self) -> Self:
        ids = [r.id for r in self.rules]
        duplicates = sorted({i for i in ids if ids.count(i) > 1})
        if duplicates:
            raise ValueError(f"duplicate rule ids {duplicates}")
        return self
