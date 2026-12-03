"""Command line: ``python -m apps.evals <command> ...``.

This file only dispatches. Each area adds its own sub-commands from its ``cli.py``.
"""

from __future__ import annotations

import argparse
import sys

from apps.evals.analysis import cli as analysis_cli
from apps.evals.runs import cli as runs_cli
from apps.evals.suites import cli as suites_cli

_REGISTRARS = (analysis_cli.register, runs_cli.register, suites_cli.register)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m apps.evals",
        description="VoicEra Evals: run suites against an agent and analyse failures.",
    )
    subparsers = parser.add_subparsers(title="commands", metavar="<command>")
    for register in _REGISTRARS:
        register(subparsers)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handler = getattr(args, "handler", None)
    if handler is None:
        parser.print_help()
        return 2
    return handler(args)


if __name__ == "__main__":
    sys.exit(main())
