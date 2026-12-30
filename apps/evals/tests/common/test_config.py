"""Config loader: committed files, bad files, version, allow-list matching, code version."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

from apps.evals.common import config as cfg
from apps.evals.common.config import AllowList, CallerSettings, load_config
from apps.evals.contracts import Run, Target

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "contracts"
ENTRY = (
    "entries:\n"
    "  - {target_id: staging-agent, label: Staging,"
    " runtime_ws_base: 'wss://a.example.com', api_base_url: 'https://b.example.com',"
    " org_id: o, agent_id: x, production: false}\n"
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
    assert config.thresholds.calls.simulated_max_turns == 12
    assert config.thresholds.latency.reply_max_s == 2.8
    assert config.thresholds.latency.reply_p90_max_s == 4
    assert config.thresholds.load.levels == [1, 5, 10, 20, 40]
    assert config.thresholds.report.retention_days == 180
    assert config.thresholds.calibration.wrong_subject_answers == 40
    assert config.thresholds.calibration.wrong_subject_fail_min == 0.95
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
            ENTRY.replace("wss://a.example.com", "https://a.example.com"),
        ),
        ("thresholds.yaml", None, ""),
        ("limits.yaml", None, "limits: [unclosed"),
        ("limits.yaml", "target_api:", "target_api_x:"),
        ("limits.yaml", "  timeout_s: 10", "  timeout_s: 10\n  bogus: 1"),
        ("limits.yaml", "[0.5, 1, 2]", "[0.5, 0, 2]"),
        ("thresholds.yaml", "  bot_stop_gap_s: 3.0", "  bot_stop_gap_s: 0.19"),
        ("thresholds.yaml", "  bot_stop_gap_s: 3.0", "  bot_stop_gap_s: 5.1"),
        (
            "thresholds.yaml",
            "  follow_bot_messages: true",
            "  follow_bot_messages: maybe",
        ),
        ("thresholds.yaml", "  follow_bot_messages: true", ""),
        (
            "thresholds.yaml",
            "  use_turn_model: true",
            "  use_turn_model: maybe",
        ),
        ("thresholds.yaml", "  use_turn_model: true", ""),
        (
            "thresholds.yaml",
            "  turn_check_after_s: 0.4",
            "  turn_check_after_s: 0.1",
        ),
        (
            "thresholds.yaml",
            "  turn_check_after_s: 0.4",
            "  turn_check_after_s: 2.1",
        ),
        (
            "thresholds.yaml",
            "  give_up_interrupting_s: 10.0",
            "  give_up_interrupting_s: 0.5",
        ),
        (
            "thresholds.yaml",
            "  give_up_interrupting_s: 10.0",
            "  give_up_interrupting_s: 61",
        ),
        (
            "thresholds.yaml",
            "  give_up_interrupting_s: 10.0",
            "  give_up_interrupting_s: maybe",
        ),
        ("thresholds.yaml", "  give_up_interrupting_s: 10.0", ""),
        (
            "thresholds.yaml",
            "  bot_speech_confidence: 0.7",
            "  bot_speech_confidence: 0.09",
        ),
        (
            "thresholds.yaml",
            "  bot_speech_confidence: 0.7",
            "  bot_speech_confidence: 1.01",
        ),
        (
            "thresholds.yaml",
            "  bot_min_speech_s: 0.1",
            "  bot_min_speech_s: -0.1",
        ),
        (
            "thresholds.yaml",
            "  bot_min_speech_s: 0.1",
            "  bot_min_speech_s: 1.1",
        ),
        (
            "thresholds.yaml",
            "  bot_stop_gap_s: 3.0",
            "  bot_stop_gap_s: 3.0\n  bogus: 1",
        ),
        ("thresholds.yaml", "  bot_stop_gap_s: 3.0", ""),
        (
            "thresholds.yaml",
            "  wait_for_last_answer: true",
            "  wait_for_last_answer: maybe",
        ),
        (
            "thresholds.yaml",
            "  hello_after_silence_s: 4.0",
            "  hello_after_silence_s: 0.4",
        ),
        (
            "thresholds.yaml",
            "  hello_after_silence_s: 4.0",
            "  hello_after_silence_s: 61",
        ),
        ("thresholds.yaml", '  hello_text: "हॅलो?"', '  hello_text: ""'),
        ("thresholds.yaml", '  hello_text: "हॅलो?"', '  hello_text: "  "'),
        ("thresholds.yaml", "  tts_model: bulbul:v4-flash", '  tts_model: ""'),
        ("thresholds.yaml", "  tts_model: bulbul:v4-flash", '  tts_model: "  "'),
        ("thresholds.yaml", "  tts_voice: nilesh_mr_conversation", '  tts_voice: ""'),
        (
            "thresholds.yaml",
            "  tts_voice: nilesh_mr_conversation",
            '  tts_voice: "  "',
        ),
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
        "caller-gap-too-low",
        "caller-gap-too-high",
        "caller-follow-not-bool",
        "missing-follow",
        "caller-turn-model-not-bool",
        "missing-turn-model",
        "caller-turn-check-too-low",
        "caller-turn-check-too-high",
        "caller-give-up-too-low",
        "caller-give-up-too-high",
        "caller-give-up-not-float",
        "missing-give-up",
        "caller-confidence-too-low",
        "caller-confidence-too-high",
        "caller-min-speech-too-low",
        "caller-min-speech-too-high",
        "unknown-caller-key",
        "missing-caller-key",
        "caller-wait-not-bool",
        "caller-hello-silence-too-low",
        "caller-hello-silence-too-high",
        "caller-hello-text-empty",
        "caller-hello-text-blank",
        "caller-tts-model-empty",
        "caller-tts-model-blank",
        "caller-tts-voice-empty",
        "caller-tts-voice-blank",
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


GOOD_RT = "wss://good.example.com"
GOOD_API = "https://api.example.com"


def target(
    runtime: str = GOOD_RT,
    api: str = GOOD_API,
    agent: str = "a1",
    target_id: str = "staging-agent",
) -> Target:
    return Target(
        target_id=target_id,
        label="t",
        runtime_ws_base=runtime,
        api_base_url=api,
        org_id="o",
        agent_id=agent,
        production=False,
    )


@pytest.mark.parametrize(
    ("runtime", "api"),
    [
        (GOOD_RT, GOOD_API),
        ("wss://GOOD.Example.com/ws", "https://API.EXAMPLE.com"),
        ("ws://localhost:8765", "http://127.0.0.1:8766"),
    ],
    ids=["match", "upper-case", "local-mock"],
)
def test_target_accepts_valid_urls(runtime: str, api: str) -> None:
    assert target(runtime, api).runtime_ws_base == runtime


@pytest.mark.parametrize(
    ("runtime", "api"),
    [
        ("wss://good.example.com@evil.example.org", GOOD_API),
        (GOOD_RT, "https://api.example.com@evil.example.org"),
        ("ws://good.example.com", GOOD_API),
        (GOOD_RT, "http://api.example.com"),
        ("wss://good.example.com:bad", GOOD_API),
        ("wss://[bad", GOOD_API),
        ("https://good.example.com", GOOD_API),
        (GOOD_RT, "wss://api.example.com"),
    ],
    ids=[
        "userinfo-runtime",
        "userinfo-api",
        "ws",
        "http",
        "bad-port",
        "bad-url",
        "wrong-runtime-scheme",
        "wrong-api-scheme",
    ],
)
def test_target_rejects_bad_urls(runtime: str, api: str) -> None:
    with pytest.raises(ValidationError):
        target(runtime, api)


def test_allowlist_find_by_id() -> None:
    listed = target()
    allowlist = AllowList(entries=[listed])
    assert allowlist.find("staging-agent") == listed
    assert allowlist.find("nope") is None
    assert AllowList(entries=[]).find("staging-agent") is None


def test_allowlist_rejects_duplicate_target_id() -> None:
    first = target(agent="a1", target_id="staging-agent")
    second = target(agent="a2", target_id="staging-agent")
    with pytest.raises(ValueError, match="duplicate"):
        AllowList(entries=[first, second])


def test_allowlist_rejects_duplicate_agent_under_different_ids() -> None:
    first = target(target_id="staging-a")
    second = target(
        runtime="wss://GOOD.Example.com/ws",
        api="https://API.EXAMPLE.com",
        target_id="staging-b",
    )
    with pytest.raises(ValueError, match="duplicate"):
        AllowList(entries=[first, second])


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


def test_committed_caller_settings() -> None:
    caller = load_config().thresholds.caller
    assert caller.bot_stop_gap_s == 3.0
    assert caller.follow_bot_messages is True
    assert caller.use_turn_model is True
    assert caller.turn_check_after_s == 0.4
    assert caller.give_up_interrupting_s == 10.0
    assert caller.bot_speech_confidence == 0.7
    assert caller.bot_min_speech_s == 0.1
    assert caller.wait_for_last_answer is True
    assert caller.hello_after_silence_s == 4.0
    assert caller.hello_text == "हॅलो?"
    assert caller.tts_model == "bulbul:v4-flash"
    assert caller.tts_voice == "nilesh_mr_conversation"


@pytest.mark.parametrize(
    "bounds",
    [(0.2, 0.2, 1.0, 0.1, 0.0, 0.5), (5.0, 2.0, 60.0, 1.0, 1.0, 60.0)],
    ids=["min", "max"],
)
def test_caller_settings_accepts_limits(
    bounds: tuple[float, float, float, float, float, float],
) -> None:
    gap, turn_check, give_up, confidence, min_speech, hello_silence = bounds
    settings = CallerSettings(
        bot_stop_gap_s=gap,
        follow_bot_messages=True,
        use_turn_model=True,
        turn_check_after_s=turn_check,
        give_up_interrupting_s=give_up,
        bot_speech_confidence=confidence,
        bot_min_speech_s=min_speech,
        wait_for_last_answer=True,
        hello_after_silence_s=hello_silence,
        hello_text="हॅलो?",
        tts_model="bulbul:v3",
        tts_voice="shubh",
    )
    assert settings.bot_stop_gap_s == gap
    assert settings.follow_bot_messages is True
    assert settings.use_turn_model is True
    assert settings.turn_check_after_s == turn_check
    assert settings.give_up_interrupting_s == give_up
    assert settings.bot_speech_confidence == confidence
    assert settings.bot_min_speech_s == min_speech
    assert settings.wait_for_last_answer is True
    assert settings.hello_after_silence_s == hello_silence
    assert settings.hello_text == "हॅलो?"
    assert settings.tts_model == "bulbul:v3"
    assert settings.tts_voice == "shubh"


def test_caller_settings_schema_has_form_metadata() -> None:
    props = CallerSettings.model_json_schema()["properties"]
    bounds = {
        "bot_stop_gap_s": (0.2, 5.0),
        "turn_check_after_s": (0.2, 2.0),
        "give_up_interrupting_s": (1.0, 60.0),
        "bot_speech_confidence": (0.1, 1.0),
        "bot_min_speech_s": (0.0, 1.0),
        "hello_after_silence_s": (0.5, 60.0),
    }
    for name in (
        *bounds,
        "follow_bot_messages",
        "use_turn_model",
        "wait_for_last_answer",
        "hello_text",
        "tts_model",
        "tts_voice",
    ):
        field = props[name]
        assert isinstance(field.get("title"), str) and field["title"]
        assert isinstance(field.get("description"), str) and field["description"]
    for name, (low, high) in bounds.items():
        field = props[name]
        assert field.get("minimum") == low
        assert field.get("maximum") == high


def _sim_caller_cls() -> type:
    from apps.evals.common.config import SimulatedCallerSettings

    return SimulatedCallerSettings


def test_committed_simulated_caller_settings() -> None:
    sim = load_config().thresholds.simulated_caller
    assert sim.stt_model == "saaras:v4"
    assert sim.llm_provider == "openai"
    assert sim.llm_model == "gpt-6-luna"
    assert sim.llm_reasoning_effort == "none"
    assert sim.llm_temperature == 0.7
    assert sim.no_answer_s == 10.0


@pytest.mark.parametrize(
    "overrides",
    [
        {"llm_temperature": 0.0, "no_answer_s": 3.0},
        {"llm_temperature": 2.0, "no_answer_s": 60.0},
        {"llm_provider": "openrouter", "llm_reasoning_effort": None},
    ],
    ids=["min-bounds", "max-bounds", "openrouter-null-effort"],
)
def test_simulated_caller_settings_accepts_valid(
    overrides: dict[str, object],
) -> None:
    base: dict[str, object] = {
        "stt_model": "saaras:v4",
        "llm_provider": "openai",
        "llm_model": "gpt-6-luna",
        "llm_reasoning_effort": "none",
        "llm_temperature": 0.7,
        "no_answer_s": 10.0,
    }
    sim = _sim_caller_cls()(**(base | overrides))
    for key, val in overrides.items():
        assert getattr(sim, key) == val


@pytest.mark.parametrize(
    "overrides",
    [
        {"llm_temperature": -0.01},
        {"llm_temperature": 2.01},
        {"no_answer_s": 2.99},
        {"no_answer_s": 60.01},
        {"stt_model": ""},
        {"stt_model": "  "},
        {"llm_model": ""},
        {"llm_model": "  "},
        {"llm_provider": "anthropic"},
    ],
    ids=[
        "temp-low",
        "temp-high",
        "no-answer-low",
        "no-answer-high",
        "stt-empty",
        "stt-blank",
        "llm-empty",
        "llm-blank",
        "unknown-provider",
    ],
)
def test_simulated_caller_settings_rejects_bad(overrides: dict[str, object]) -> None:
    base: dict[str, object] = {
        "stt_model": "saaras:v4",
        "llm_provider": "openai",
        "llm_model": "gpt-6-luna",
        "llm_reasoning_effort": "none",
        "llm_temperature": 0.7,
        "no_answer_s": 10.0,
    }
    with pytest.raises(ValidationError):
        _sim_caller_cls()(**(base | overrides))


def test_simulated_caller_settings_schema_has_titles() -> None:
    props = _sim_caller_cls().model_json_schema()["properties"]
    for name in (
        "stt_model",
        "llm_provider",
        "llm_model",
        "llm_reasoning_effort",
        "llm_temperature",
        "no_answer_s",
    ):
        field = props[name]
        assert isinstance(field.get("title"), str) and field["title"]
