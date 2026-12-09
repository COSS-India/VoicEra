"""Request-param rewrite for OpenAI reasoning models.

Live 400s from the OpenAI API for these models:
  - "temperature ... Only the default (1) value is supported"
  - "max_tokens is not supported with this model. Use max_completion_tokens"
Lowest accepted ``reasoning_effort`` was probed live ("none" is rejected).
"""

from __future__ import annotations

from typing import Any

REASONING_EFFORT: dict[str, str] = {
    "gpt-5": "minimal",
    "gpt-5-mini": "minimal",
    "gpt-5-nano": "minimal",
}


def apply_reasoning_params(
    model: str | None, params: dict[str, Any], *, nest_extra: bool = False
) -> dict[str, Any]:
    """Rewrite ``params`` for exact-match reasoning models; others pass through."""
    if model not in REASONING_EFFORT:
        return params
    out = {k: v for k, v in params.items() if k not in ("temperature", "top_p", "max_tokens")}
    if "max_tokens" in params:
        out["max_completion_tokens"] = params["max_tokens"]
    effort = REASONING_EFFORT[model]
    if nest_extra:
        out["extra"] = {"reasoning_effort": effort}
    else:
        out["reasoning_effort"] = effort
    return out
