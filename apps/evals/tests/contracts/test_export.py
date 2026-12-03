"""The JSON Schema export and its ``--check``."""

from __future__ import annotations

from pathlib import Path

import pytest

from apps.evals.contracts import export


def test_committed_schema_files_are_up_to_date() -> None:
    assert export.stale_files() == [], "run: python -m apps.evals.contracts.export"


def test_check_fails_until_the_files_are_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(export, "SCHEMA_DIR", tmp_path)
    assert export.main(["--check"]) == 1
    assert export.main([]) == 0
    assert export.main(["--check"]) == 0
