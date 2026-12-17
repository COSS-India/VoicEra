"""Config loader: committed files, bad files, version, allow-list matching, code version."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from apps.evals.common import config as cfg
from apps.evals.common.config import load_config


@pytest.fixture
def config_dir(tmp_path: Path) -> Path:
    """A copy of the committed config folder, safe to edit."""
    return Path(shutil.copytree(cfg.CONFIG_DIR, tmp_path / "config"))


def edit(folder: Path, name: str, old: str | None, new: str) -> None:
    """Replace ``old`` with ``new`` in a file; ``old=None`` replaces the whole file."""
    path = folder / name
    text = path.read_text(encoding="utf-8")
    assert old is None or old in text
    path.write_text(new if old is None else text.replace(old, new), encoding="utf-8")


def test_committed_files_load() -> None:
    config = load_config()
    assert (
        config.limits.max_parallel_calls,
        config.limits.max_calls_per_run,
        config.limits.max_call_s,
    ) == (50, 500, 180)
    assert config.thresholds.latency.reply_max_s == 2.8
    assert config.thresholds.latency.reply_p90_max_s == 4
    assert config.thresholds.load.levels == [1, 5, 10, 20, 40]
    assert config.thresholds.report.retention_days == 180


@pytest.mark.parametrize(
    ("name", "old", "new"),
    [
        ("limits.yaml", "max_call_s: 180", "max_call_s: 180\nextra: 1"),
        ("thresholds.yaml", "  judge_runs: 3", "  judge_runs: 3\n  bogus: 1"),
        ("limits.yaml", "max_call_s: 180", ""),
        ("limits.yaml", "max_call_s: 180", "max_call_s: 180\nmax_call_s: 1"),
        ("limits.yaml", "max_parallel_calls: 50", "max_parallel_calls: 0"),
        ("thresholds.yaml", "stop_failed_ratio: 0.20", "stop_failed_ratio: 20"),
        ("thresholds.yaml", None, ""),
        ("limits.yaml", None, "limits: [unclosed"),
    ],
    ids=[
        "unknown-top",
        "unknown-nested",
        "missing",
        "duplicate-key",
        "zero-limit",
        "ratio-20",
        "empty-file",
        "broken-yaml",
    ],
)
def test_bad_file_is_rejected_with_its_name(
    config_dir: Path, name: str, old: str | None, new: str
) -> None:
    edit(config_dir, name, old, new)
    with pytest.raises(ValueError, match=f"^{name}: "):
        load_config(config_dir)


def test_version_is_stable(config_dir: Path) -> None:
    assert (
        load_config().version
        == load_config().version
        == load_config(config_dir).version
    )


@pytest.mark.parametrize(
    ("name", "old", "new"),
    [
        ("limits.yaml", "max_call_s: 180", "max_call_s: 181"),
        ("thresholds.yaml", "judge_runs: 3", "judge_runs: 4"),
        ("limits.yaml", "X-R12: calls", "X-R12: calls!"),
    ],
    ids=["limits", "thresholds", "comment"],
)
def test_version_changes_with_any_edit(
    config_dir: Path, name: str, old: str, new: str
) -> None:
    before = load_config(config_dir).version
    edit(config_dir, name, old, new)
    assert load_config(config_dir).version != before
