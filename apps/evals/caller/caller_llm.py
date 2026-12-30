"""Decide the simulated caller's next turn from a scenario brief and history."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal

import yaml
from pydantic import Field, StrictBool, ValidationError

from apps.evals.caller.place_call import CallSetup
from apps.evals.caller.services import (
    PROVIDER_LABELS,
    Request,
    ServiceFailed,
    post,
    read_api_key,
)
from apps.evals.common.config import CONFIG_DIR
from apps.evals.contracts import Brief, ContractModel
from apps.providers.cloud.openrouter.catalog import BASE_URL as OPENROUTER_BASE_URL
from apps.runtime.services.backend import backend_client

if TYPE_CHECKING:
    from apps.evals.common.config import SimulatedCallerSettings

PROMPT_FILE = CONFIG_DIR / "caller_prompt.yaml"
_NonBlankStr = Annotated[str, Field(pattern=r"\S")]
_BASE_URLS = {
    "openai": "https://api.openai.com/v1",
    "openrouter": OPENROUTER_BASE_URL,
}
_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "caller_reply",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "say": {"type": "string"},
                "end": {"type": "boolean"},
                "goal_met": {"type": "boolean"},
            },
            "required": ["say", "end", "goal_met"],
            "additionalProperties": False,
        },
    },
}


@dataclass(frozen=True)
class Said:
    """One turn in the conversation; agent text None = no answer, '' = unclear."""

    who: Literal["agent", "caller"]
    text: str | None


@dataclass(frozen=True)
class Reply:
    """Structured next-turn decision returned by the caller LLM."""

    say: str
    end: bool
    goal_met: bool


Decide = Callable[[list[Said]], Awaitable[Reply]]


class CallerPrompt(ContractModel):
    """Domain-free prompt template for the simulated caller."""

    version: _NonBlankStr
    system: _NonBlankStr
    no_answer: _NonBlankStr
    unclear: _NonBlankStr


class _ReplyWire(ContractModel):
    say: _NonBlankStr
    end: StrictBool
    goal_met: StrictBool


def load_prompt(path: Path = PROMPT_FILE) -> CallerPrompt:
    """Load and validate the simulated caller prompt YAML."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return CallerPrompt.model_validate(data)


def _system_message(prompt: CallerPrompt, brief: Brief) -> str:
    lines = [
        f"Role: {brief.role}",
        f"Problem: {brief.problem}",
        f"Style: {brief.style}",
        f"Goal: {brief.goal}",
        f"End rule: {brief.end_rule}",
    ]
    if brief.facts:
        lines.append("Facts:")
        lines.extend(f"- {k}: {v}" for k, v in brief.facts.items())
    sep = "" if prompt.system.endswith("\n") else "\n"
    return f"{prompt.system}{sep}" + "\n".join(lines)


def _history_messages(prompt: CallerPrompt, history: list[Said]) -> list[dict[str, str]]:
    messages: list[dict[str, str]] = []
    for turn in history:
        if turn.who == "caller":
            messages.append({"role": "assistant", "content": turn.text or ""})
        elif turn.text is None:
            messages.append({"role": "user", "content": prompt.no_answer})
        elif turn.text == "":
            messages.append({"role": "user", "content": prompt.unclear})
        else:
            messages.append({"role": "user", "content": turn.text})
    return messages


def _is_marathi(text: str) -> bool:
    dev = sum("\u0900" <= ch <= "\u097f" and ch.isalpha() for ch in text)
    lat = sum(ch.isascii() and ch.isalpha() for ch in text)
    return dev > lat


def _parse_reply(data: dict[str, Any]) -> Reply | None:
    try:
        parsed = _ReplyWire.model_validate_json(
            data["choices"][0]["message"]["content"]
        )
    except (KeyError, IndexError, TypeError, ValidationError):
        return None
    say = parsed.say.strip()
    if not _is_marathi(say):
        return None
    return Reply(say=say, end=parsed.end, goal_met=parsed.goal_met)


async def open_caller_llm(
    settings: SimulatedCallerSettings,
    brief: Brief,
    *,
    setup: CallSetup,
    run_id: str | None,
) -> Decide:
    """Open a caller-LLM decision function for one scenario brief."""
    prompt = load_prompt()
    key = await read_api_key(settings.llm_provider, setup.backend or backend_client)
    label = PROVIDER_LABELS[settings.llm_provider]
    url = f"{_BASE_URLS[settings.llm_provider]}/chat/completions"
    headers = {"Authorization": f"Bearer {key}"}
    sys_msg = {"role": "system", "content": _system_message(prompt, brief)}

    async def _decide(history: list[Said]) -> Reply:
        payload: dict[str, Any] = {
            "model": settings.llm_model,
            "temperature": settings.llm_temperature,
            "messages": [sys_msg, *_history_messages(prompt, history)],
            "response_format": _RESPONSE_FORMAT,
        }
        if settings.llm_reasoning_effort is not None:
            payload["reasoning_effort"] = settings.llm_reasoning_effort
        req = Request(
            service=settings.llm_provider,
            data_type="conversation",
            label=f"{label} caller LLM",
            url=url,
            headers=headers,
            bytes_out=len(json.dumps(payload, ensure_ascii=False).encode("utf-8")),
            body={"json": payload},
        )
        for _ in range(2):
            reply = _parse_reply(await post(setup, run_id, req))
            if reply is not None:
                return reply
        raise ServiceFailed(f"{label} gave no usable reply")

    return _decide
