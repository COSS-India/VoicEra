"""The package skeleton: CLI entry point and service app."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.evals import __main__ as cli
from apps.evals.app import app

REPO_ROOT = Path(__file__).resolve().parents[3]


def test_module_help_runs() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "apps.evals", "--help"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "usage: python -m apps.evals" in result.stdout


def test_no_command_prints_help_and_fails(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main([]) == 2
    assert "usage:" in capsys.readouterr().out


def test_registered_command_is_dispatched(monkeypatch: pytest.MonkeyPatch) -> None:
    def register(subparsers: argparse._SubParsersAction) -> None:
        ping = subparsers.add_parser("ping")
        ping.add_argument("--code", type=int, default=0)
        ping.set_defaults(handler=lambda args: args.code)

    monkeypatch.setattr(cli, "_REGISTRARS", (register,))
    assert cli.main(["ping", "--code", "7"]) == 7


def test_health() -> None:
    response = TestClient(app).get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "voicera-evals"}
