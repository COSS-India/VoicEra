"""Guard: no LLM tool may transfer or dial out."""

from __future__ import annotations

import ast
from pathlib import Path

_SERVICES = Path(__file__).resolve().parents[1] / "services"
_SETTERS = {"set_tools", "_append_tools"}


def _registered_tool_names() -> set[str]:
    names: set[str] = set()
    for path in _SERVICES.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            called = getattr(func, "attr", None) or getattr(func, "id", None)
            if called in _SETTERS:
                names.update(
                    n.id for arg in node.args for n in ast.walk(arg) if isinstance(n, ast.Name)
                )
    return names


def test_no_transfer_or_dial_tools() -> None:
    """Platform calls must not transfer/dial out; gate any such tool on platform_telephony."""
    names = _registered_tool_names()
    assert "end_conversation" in names  # scan actually sees the registrations
    offenders = {n for n in names if "transfer" in n.lower() or "dial" in n.lower()}
    assert not offenders, offenders
