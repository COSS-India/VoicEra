"""Parameter fixups for OpenAI reasoning models (gpt-5 family)."""

from __future__ import annotations

from typing import Any


def apply_reasoning_params(
    model: str | None, params: dict[str, Any], *, nest_extra: bool = False
) -> dict[str, Any]:
    """gpt-5 models reject temperature/top_p and max_tokens; drop the former and
    rename the latter to max_completion_tokens. OpenAI/Azure gpt-5 (name starts
    with "gpt-5") also get reasoning_effort=minimal so a small token cap is not
    consumed by hidden reasoning (empty replies) and latency stays low; pass
    nest_extra=True for pipecat settings constructors, which take it via extra.
    Other models pass through unchanged."""
    if not model or "gpt-5" not in model:
        return params
    out = {k: v for k, v in params.items() if k not in ("temperature", "top_p")}
    if "max_tokens" in out:
        out["max_completion_tokens"] = out.pop("max_tokens")
    if model.startswith("gpt-5"):
        effort = {"reasoning_effort": "minimal"}
        out.update({"extra": effort} if nest_extra else effort)
    return out
