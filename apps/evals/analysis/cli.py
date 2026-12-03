"""``python -m apps.evals`` sub-commands for analysis."""

from __future__ import annotations

import argparse


def register(subparsers: argparse._SubParsersAction) -> None:
    """Add this area's sub-commands.

    Each sub-command sets its handler with ``set_defaults(handler=fn)``; ``fn(args)``
    returns the exit code.
    """
