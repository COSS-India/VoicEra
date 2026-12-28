"""Config loader: committed files, bad files, version, allow-list matching, code version."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from apps.evals.common import config as cfg
from apps.evals.common.config import AllowEntry, AllowList, load_config
from apps.evals.contracts import Run, Target

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "contracts"
ENTRY = (
    "entries:\n  - {runtime_host: a.example.com, api_host: b.example.com,"
    " agent_id: x, production: false}\n"
)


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
    assert config.limits.target_api.timeout_s == 10
    assert config.limits.target_api.retry_delays_s == [0.5, 1, 2]
    assert config.thresholds.latency.reply_max_s == 2.8
    assert config.thresholds.latency.reply_p90_max_s == 4
    assert config.thresholds.load.levels == [1, 5, 10, 20, 40]
    assert config.thresholds.report.retention_days == 180
    assert config.allowlist.entries == []


@pytest.mark.parametrize(
    ("name", "old", "new"),
    [
        ("limits.yaml", "max_call_s: 180", "max_call_s: 180\nextra: 1"),
        ("thresholds.yaml", "  judge_runs: 3", "  judge_runs: 3\n  bogus: 1"),
        ("limits.yaml", "max_call_s: 180", ""),
        ("limits.yaml", "max_call_s: 180", "max_call_s: 180\nmax_call_s: 1"),
        ("limits.yaml", "max_parallel_calls: 50", "max_parallel_calls: 0"),
        ("thresholds.yaml", "stop_failed_ratio: 0.20", "stop_failed_ratio: 20"),
        (
            "allowlist.yaml",
            "entries: []",
            ENTRY.replace(", production: false", ""),
        ),
        ("allowlist.yaml", "entries: []", ENTRY + ENTRY.splitlines()[1] + "\n"),
        (
            "allowlist.yaml",
            "entries: []",
            ENTRY.replace("a.example.com", "https://a.example.com"),
        ),
        ("thresholds.yaml", None, ""),
        ("limits.yaml", None, "limits: [unclosed"),
        ("limits.yaml", "target_api:", "target_api_x:"),
        ("limits.yaml", "  timeout_s: 10", "  timeout_s: 10\n  bogus: 1"),
        ("limits.yaml", "[0.5, 1, 2]", "[0.5, 0, 2]"),
    ],
    ids=[
        "unknown-top",
        "unknown-nested",
        "missing",
        "duplicate-key",
        "zero-limit",
        "ratio-20",
        "no-production",
        "duplicate-entry",
        "host-url",
        "empty-file",
        "broken-yaml",
        "no-target-api",
        "unknown-target-api-key",
        "zero-delay",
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
        ("allowlist.yaml", "entries: []", ENTRY),
        ("limits.yaml", "X-R12: calls", "X-R12: calls!"),
    ],
    ids=["limits", "thresholds", "allowlist", "comment"],
)
def test_version_changes_with_any_edit(
    config_dir: Path, name: str, old: str, new: str
) -> None:
    before = load_config(config_dir).version
    edit(config_dir, name, old, new)
    assert load_config(config_dir).version != before


def entry(
    runtime: str = "good.example.com", api: str = "api.example.com", agent: str = "a1"
) -> AllowEntry:
    return AllowEntry(
        runtime_host=runtime, api_host=api, agent_id=agent, production=False
    )


def target(runtime: str, api: str, agent: str = "a1") -> Target:
    return Target(
        target_id="t",
        label="t",
        runtime_ws_base=runtime,
        api_base_url=api,
        org_id="o",
        agent_id=agent,
        token_ref="ref",
    )


GOOD_RT = "wss://good.example.com"
GOOD_API = "https://api.example.com"
LISTED = AllowList(entries=[entry(), entry("localhost:8765", "127.0.0.1:8766", "mock")])


@pytest.mark.parametrize(
    ("runtime", "api", "agent"),
    [
        (GOOD_RT, GOOD_API, "a1"),
        ("wss://GOOD.Example.com/ws", "https://API.EXAMPLE.com", "a1"),
        ("ws://localhost:8765", "http://127.0.0.1:8766", "mock"),
    ],
    ids=["match", "upper-case", "local-mock"],
)
def test_find_matches(runtime: str, api: str, agent: str) -> None:
    assert LISTED.find(target(runtime, api, agent)) is not None


@pytest.mark.parametrize(
    ("runtime", "api", "agent"),
    [
        ("wss://good.example.com.evil.example.org", GOOD_API, "a1"),
        ("wss://good.example.com@evil.example.org", GOOD_API, "a1"),
        (GOOD_RT, "https://api.example.com.evil.example.org", "a1"),
        (GOOD_RT, "https://api.example.com@evil.example.org", "a1"),
        ("wss://good.example.com:444", GOOD_API, "a1"),
        (GOOD_RT, "https://api.example.com:444", "a1"),
        (GOOD_RT, GOOD_API, "other"),
        ("ws://good.example.com", GOOD_API, "a1"),
        (GOOD_RT, "http://api.example.com", "a1"),
        (GOOD_RT, "https://other.example.com", "a1"),
        ("wss://good.example.com:bad", GOOD_API, "a1"),
        ("wss://[bad", GOOD_API, "a1"),
    ],
    ids=[
        "lookalike-runtime",
        "userinfo-runtime",
        "lookalike-api",
        "userinfo-api",
        "port-runtime",
        "port-api",
        "agent",
        "ws",
        "http",
        "api-host",
        "bad-port",
        "bad-url",
    ],
)
def test_find_refuses(runtime: str, api: str, agent: str) -> None:
    assert LISTED.find(target(runtime, api, agent)) is None


def test_find_on_empty_list_is_none() -> None:
    assert AllowList(entries=[]).find(target(GOOD_RT, GOOD_API)) is None


@pytest.fixture
def no_git_sha(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GIT_SHA", raising=False)


def fake_run(result: object):
    def run(*args: object, **kwargs: object) -> object:
        if isinstance(result, Exception):
            raise result
        return result

    return run


def test_git_sha_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_SHA", "abc1234")
    monkeypatch.setattr(cfg.subprocess, "run", fake_run(RuntimeError("not used")))
    assert cfg.code_version() == "abc1234"


@pytest.mark.parametrize("env", [None, ""], ids=["unset", "empty"])
def test_code_version_from_git(
    monkeypatch: pytest.MonkeyPatch, env: str | None
) -> None:
    monkeypatch.delenv("GIT_SHA", raising=False)
    if env is not None:
        monkeypatch.setenv("GIT_SHA", env)
    done = subprocess.CompletedProcess([], 0, stdout="f" * 40 + "-dirty\n")
    monkeypatch.setattr(cfg.subprocess, "run", fake_run(done))
    assert cfg.code_version() == "f" * 40 + "-dirty"


@pytest.mark.parametrize(
    "error",
    [subprocess.CalledProcessError(128, "git"), FileNotFoundError("git")],
    ids=["not-a-repo", "git-missing"],
)
@pytest.mark.usefixtures("no_git_sha")
def test_code_version_without_git_fails(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    monkeypatch.setattr(cfg.subprocess, "run", fake_run(error))
    with pytest.raises(RuntimeError, match="GIT_SHA"):
        cfg.code_version()


def test_run_versions_fit_in_a_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_SHA", "abc1234")
    config = load_config()
    versions = cfg.run_versions(config)
    assert versions == {"code": "abc1234", "config": config.version}
    data = json.loads((FIXTURES / "run.json").read_text(encoding="utf-8"))
    assert Run.model_validate({**data, "versions": versions}).versions == versions
