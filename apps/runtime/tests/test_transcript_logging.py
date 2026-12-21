"""Transcript text must never reach an INFO log line."""

from __future__ import annotations

import ast
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from loguru import logger

from apps.runtime.services.pipecat.events.logging import register_turn_logging_handlers

APPS = Path(__file__).resolve().parents[2]
# Identifiers that hold what the caller or the agent said.
TRANSCRIPT_NAME = re.compile(
    r"^(text|transcript|content|user_message|query|params|final_audio|custom_variables)$"
    r"|_text$|_transcript$"
)


class _FakeAggregator:
    def __init__(self) -> None:
        self.handlers: dict[str, object] = {}

    def event_handler(self, name: str):
        def register(fn):
            self.handlers[name] = fn
            return fn

        return register


@pytest.mark.asyncio
async def test_turn_text_is_not_logged_at_info(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PII_REDACTION_ENABLED", "false")
    user, assistant = _FakeAggregator(), _FakeAggregator()
    register_turn_logging_handlers(user, assistant, session_label="test")

    lines: list[str] = []
    sink = logger.add(lambda message: lines.append(str(message)), level="INFO")
    try:
        said = SimpleNamespace(timestamp="t0", content="I am Ramesh, 12 MG Road")
        await user.handlers["on_user_turn_stopped"](None, None, said)
        reply = SimpleNamespace(timestamp="t1", content="Noted, Ramesh", interrupted=False)
        await assistant.handlers["on_assistant_turn_stopped"](None, reply)
    finally:
        logger.remove(sink)

    joined = "".join(lines)
    assert "Ramesh" not in joined and "MG Road" not in joined
    assert f"({len(said.content)} chars)" in joined and f"({len(reply.content)} chars)" in joined


def _names(node: ast.AST) -> list[str]:
    """Identifiers and string keys in ``node``, skipping ``len(...)`` and HTTP ``response.*``."""
    if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "len":
        return []
    if isinstance(node, ast.Attribute) and getattr(node.value, "id", None) in {"response", "resp"}:
        return []
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]  # dict keys, as in call_log.get("custom_variables")
    found: list[str] = []
    if isinstance(node, ast.Name):
        found.append(node.id)
    elif isinstance(node, ast.Attribute):
        found.append(node.attr)
    for child in ast.iter_child_nodes(node):
        found.extend(_names(child))
    return found


def test_no_transcript_text_in_info_log_calls() -> None:
    offenders = []
    for package in ("runtime", "providers", "telephony"):
        for path in (APPS / package).rglob("*.py"):
            if "tests" in path.relative_to(APPS).parts:
                continue
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if not (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr in {"info", "success", "warning"}
                    and getattr(node.func.value, "id", None) == "logger"
                ):
                    continue
                args = [*node.args[1:], *(kw.value for kw in node.keywords)]
                if node.args and isinstance(node.args[0], ast.JoinedStr):
                    args.append(node.args[0])
                if any(TRANSCRIPT_NAME.search(name) for arg in args for name in _names(arg)):
                    offenders.append(f"{path.relative_to(APPS.parent)}:{node.lineno}")
    assert not offenders, "Transcript text logged at INFO or above; log its length instead:\n" + (
        "\n".join(sorted(offenders))
    )
