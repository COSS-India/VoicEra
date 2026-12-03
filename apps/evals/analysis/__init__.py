"""Failure analysis: group findings into issues and attribute each to a layer (WS1)."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from apps.evals.contracts import Finding, Issue

if TYPE_CHECKING:
    # Added in CP-2.
    from apps.evals.common.target_client import TargetClient


async def analyse(
    findings: list[Finding],
    client_for: Callable[[str], TargetClient],
    compare_to: str | None = None,
) -> list[Issue]:
    """Group findings into issues and attribute each to a suspected layer.

    ``client_for`` returns the ``TargetClient`` for an instance name, for fetching call
    artifacts. ``compare_to`` is a previous analysis id, for ``status_vs_previous``.
    """
    raise NotImplementedError("analyse is implemented in WS1")
