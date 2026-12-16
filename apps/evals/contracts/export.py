"""Write the contracts' JSON Schema files to ``contracts/schema/``.

    python -m apps.evals.contracts.export           # (re)write the files
    python -m apps.evals.contracts.export --check   # exit 1 if any file is out of date

Run it after changing a contract model and commit the result.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter

from apps.evals.contracts import (
    Finding,
    FrameLogLine,
    JudgeVerdict,
    Rubric,
    RuleResult,
    Run,
    Scenario,
    Target,
    TestCall,
    TurnTrace,
    WordTime,
)

SCHEMA_DIR = Path(__file__).parent / "schema"

# File stem -> model. Nested models (Brief, ScenarioTurn, ...) are embedded under $defs.
SCHEMAS: dict[str, TypeAdapter[Any]] = {
    "target": TypeAdapter(Target),
    "run": TypeAdapter(Run),
    "scenario": TypeAdapter(Scenario),
    "test_call": TypeAdapter(TestCall),
    "frame_log_line": TypeAdapter(FrameLogLine),
    "turn_trace": TypeAdapter(TurnTrace),
    "rule_result": TypeAdapter(RuleResult),
    "word_time": TypeAdapter(WordTime),
    "rubric": TypeAdapter(Rubric),
    "judge_verdict": TypeAdapter(JudgeVerdict),
    "finding": TypeAdapter(Finding),
}


def render(adapter: TypeAdapter[Any]) -> str:
    """The schema file's exact contents."""
    return json.dumps(adapter.json_schema(), indent=2, ensure_ascii=False) + "\n"


def stale_files(schema_dir: Path | None = None) -> list[str]:
    """Names of schema files that are missing or differ from the models."""
    schema_dir = schema_dir or SCHEMA_DIR
    stale = []
    for stem, adapter in SCHEMAS.items():
        path = schema_dir / f"{stem}.schema.json"
        if not path.is_file() or path.read_text(encoding="utf-8") != render(adapter):
            stale.append(path.name)
    return stale


def write_all(schema_dir: Path | None = None) -> list[Path]:
    schema_dir = schema_dir or SCHEMA_DIR
    schema_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for stem, adapter in SCHEMAS.items():
        path = schema_dir / f"{stem}.schema.json"
        path.write_text(render(adapter), encoding="utf-8")
        written.append(path)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m apps.evals.contracts.export",
        description="Write the contracts' JSON Schema files.",
    )
    parser.add_argument(
        "--check", action="store_true", help="only report files that are out of date"
    )
    args = parser.parse_args(argv)

    if args.check:
        stale = stale_files()
        if stale:
            print(
                f"Out of date: {', '.join(stale)}. "
                "Run python -m apps.evals.contracts.export."
            )
            return 1
        print("JSON Schema files are up to date.")
        return 0

    for path in write_all():
        print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
