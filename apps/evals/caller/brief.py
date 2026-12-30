"""Draft a simulated-caller Brief from one source passage (S1-R15, S1-R16)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Self

import yaml
from pydantic import Field, StrictInt, TypeAdapter, ValidationError, model_validator

from apps.evals.caller.caller_llm import ChatJob, open_chat
from apps.evals.caller.place_call import CallSetup
from apps.evals.caller.services import PROVIDER_LABELS, ServiceFailed
from apps.evals.common.config import CONFIG_DIR
from apps.evals.contracts import Brief, ContractModel

if TYPE_CHECKING:
    from apps.evals.common.config import SimulatedCallerSettings

PROMPT_FILE = CONFIG_DIR / "brief_prompt.yaml"
_NonBlankStr = Annotated[str, Field(pattern=r"\S")]
_PLACEHOLDERS = frozenset(
    {
        "",  # blank
        "not specified",
        "unspecified",
        "not mentioned",
        "not provided",
        "unknown",
        "n/a",
    }
)
_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "caller_brief",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "role": {"type": "string"},
                "problem": {"type": "string"},
                "style": {"type": "string"},
                "goal": {"type": "string"},
                "end_rule": {"type": "string"},
                "facts": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "value": {"type": "string"},
                        },
                        "required": ["name", "value"],
                        "additionalProperties": False,
                    },
                },
                "answers": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "number": {"type": "integer"},
                            "answer": {"type": "string"},
                        },
                        "required": ["number", "answer"],
                        "additionalProperties": False,
                    },
                },
            },
            "required": [
                "role",
                "problem",
                "style",
                "goal",
                "end_rule",
                "facts",
                "answers",
            ],
            "additionalProperties": False,
        },
    },
}
_BRIEF_JOB = ChatJob(
    name="brief writer",
    data_type="passage",
    response_format=_RESPONSE_FORMAT,
)


class Passage(ContractModel):
    """One source passage and any follow-up questions to answer in the brief."""

    id: _NonBlankStr
    text: _NonBlankStr
    questions: list[_NonBlankStr] = Field(default_factory=list)

    @model_validator(mode="after")
    def _unique_questions(self) -> Self:
        if len(set(self.questions)) != len(self.questions):
            raise ValueError("a question cannot be listed twice")
        return self


class BriefPrompt(ContractModel):
    """Domain-free prompt templates for drafting caller briefs."""

    version: _NonBlankStr
    information: _NonBlankStr
    questions: _NonBlankStr


class _FactWire(ContractModel):
    name: str
    value: str


class _AnswerWire(ContractModel):
    number: StrictInt
    answer: str


class _BriefWire(ContractModel):
    role: _NonBlankStr
    problem: _NonBlankStr
    style: _NonBlankStr
    goal: _NonBlankStr
    end_rule: _NonBlankStr
    facts: list[_FactWire]
    answers: list[_AnswerWire]


BuildBrief = Callable[[Passage, str], Awaitable[Brief]]
_PASSAGE_LIST = TypeAdapter(list[Passage])


def load_brief_prompt(path: Path = PROMPT_FILE) -> BriefPrompt:
    """Load and validate the brief-builder prompt YAML."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return BriefPrompt.model_validate(data)


def load_passages(path: Path) -> dict[str, Passage]:
    """Load and validate source passages from YAML, keyed by passage id."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    passages = _PASSAGE_LIST.validate_python(raw)
    by_id: dict[str, Passage] = {}
    for passage in passages:
        if passage.id in by_id:
            raise ValueError(f"duplicate passage id: {passage.id}")
        by_id[passage.id] = passage
    return by_id


def _user_message(passage: Passage, who: str) -> str:
    parts = [f"Person to play: {who.strip()}", "", "Passage:", passage.text]
    if passage.questions:
        parts.extend(["", "Questions:"])
        parts.extend(f"{i}. {q}" for i, q in enumerate(passage.questions, 1))
    return "\n".join(parts)


def _messages(prompt: BriefPrompt, passage: Passage, who: str) -> list[dict[str, str]]:
    sys_text = prompt.questions if passage.questions else prompt.information
    return [
        {"role": "system", "content": sys_text},
        {"role": "user", "content": _user_message(passage, who)},
    ]


class _Unusable(Exception):
    pass


def _is_missing_value(value: str) -> bool:
    cleaned = value.strip().rstrip(".").strip().lower()
    return cleaned in _PLACEHOLDERS


def _has_missing_fact(facts: list[_FactWire]) -> bool:
    return any(
        not item.name.strip() or _is_missing_value(item.value) for item in facts
    )


def _index_answers(answers: list[_AnswerWire], question_count: int) -> dict[int, str]:
    by_num = {item.number: item.answer.strip() for item in answers}
    valid = range(1, question_count + 1)
    if len(by_num) != len(answers) or not set(by_num).issubset(valid):
        raise _Unusable("answers do not match the questions")
    missing = next((n for n in valid if _is_missing_value(by_num.get(n, ""))), None)
    if missing is not None:
        raise _Unusable(f"no answer to question {missing}")
    return by_num


def _merge_facts(
    wire_facts: list[_FactWire], questions: list[str], by_num: dict[int, str]
) -> dict[str, str]:
    pairs = [
        *((item.name.strip(), item.value.strip()) for item in wire_facts),
        *((q, by_num[num]) for num, q in enumerate(questions, 1)),
    ]
    facts = dict(pairs)
    if len(facts) != len(pairs):
        raise _Unusable("a fact is given twice")
    return facts


def _parse_brief(content: str | None, passage: Passage) -> Brief:
    try:
        wire = _BriefWire.model_validate_json(content or "")
    except ValidationError as exc:
        raise _Unusable("unreadable reply") from exc
    if _has_missing_fact(wire.facts):
        raise _Unusable("a fact has no value")
    by_num = _index_answers(wire.answers, len(passage.questions))
    facts = _merge_facts(wire.facts, passage.questions, by_num)
    return Brief(
        role=wire.role.strip(),
        facts=facts,
        problem=wire.problem.strip(),
        style=wire.style.strip(),
        goal=wire.goal.strip(),
        end_rule=wire.end_rule.strip(),
        source_passage_id=passage.id,
    )


async def open_brief_builder(
    settings: SimulatedCallerSettings,
    *,
    setup: CallSetup,
    run_id: str | None,
) -> BuildBrief:
    """Open a brief-builder that drafts a caller Brief for a person to check."""
    prompt = load_brief_prompt()
    chat = await open_chat(settings, _BRIEF_JOB, setup=setup, run_id=run_id)
    label = PROVIDER_LABELS[settings.llm_provider]

    async def _build(passage: Passage, who: str) -> Brief:
        if not who.strip():
            raise ValueError("who must not be blank")
        messages = _messages(prompt, passage, who)
        reason = "unreadable reply"
        for _ in range(2):
            try:
                return _parse_brief(await chat(messages), passage)
            except _Unusable as exc:
                reason = str(exc)
        raise ServiceFailed(f"{label} wrote no usable brief: {reason}")

    return _build
