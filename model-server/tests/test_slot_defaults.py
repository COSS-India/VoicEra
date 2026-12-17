"""Per-model vLLM limits: llm/<model>/slot.env, applied by the start script.

Gemma 4 26B A4B cannot start inside Compose's default 0.10 GPU memory fraction,
so the script has to write the model's own limits into .env -- without
clobbering an operator's tuning on a re-run, and with an exported variable
always winning. These run the script's own functions in bash against a scratch
.env, so they test behaviour, not spelling.
"""
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import find_setup

ROOT = Path(__file__).resolve().parent.parent
SETUP = find_setup()

needs_bash = pytest.mark.skipif(
    SETUP is None or shutil.which("bash") is None, reason="start script or bash missing"
)


def _function(src: str, name: str) -> str:
    start = src.index(f"{name}() {{")
    return src[start:src.index("\n}\n", start) + 3]


def run(tmp_path, env_text: str, prev: str, model: str, slot_env: str, exported=None) -> dict:
    src = SETUP.read_text(encoding="utf-8").replace("\r\n", "\n")
    (tmp_path / ".env").write_text(env_text)
    slot = tmp_path / "slot.env"
    slot.write_text(slot_env)
    script = "\n".join([
        'warn() { echo "WARN: $1"; }',
        _function(src, "env_now"),
        _function(src, "set_env"),
        _function(src, "apply_slot_defaults"),
        f'apply_slot_defaults "{slot}" "{prev}" "{model}"',
    ])
    env = {"PATH": "/usr/bin:/bin", "MS_DIR": str(tmp_path), **(exported or {})}
    out = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, check=True)
    values = dict(re.findall(r"^(\w+)=(.*)$", (tmp_path / ".env").read_text(), re.M))
    values["_stdout"] = out.stdout
    return values


GEMMA = "VLLM_GPU_MEMORY_UTILIZATION=0.25\nVLLM_MAX_NUM_SEQS=50\n"
FRESH = "LLM_MODEL=\nVLLM_GPU_MEMORY_UTILIZATION=0.10\nVLLM_MAX_NUM_SEQS=20\n"


@needs_bash
def test_choosing_a_model_applies_its_limits_over_env_example_values(tmp_path):
    env = run(tmp_path, FRESH, prev="", model="gemma-4-26b-a4b", slot_env=GEMMA)
    assert env["VLLM_GPU_MEMORY_UTILIZATION"] == "0.25"
    assert env["VLLM_MAX_NUM_SEQS"] == "50"


@needs_bash
def test_a_rerun_with_the_same_model_keeps_operator_tuning(tmp_path):
    tuned = "LLM_MODEL=gemma-4-26b-a4b\nVLLM_GPU_MEMORY_UTILIZATION=0.30\nVLLM_MAX_NUM_SEQS=64\n"
    env = run(tmp_path, tuned, prev="gemma-4-26b-a4b", model="gemma-4-26b-a4b", slot_env=GEMMA)
    assert env["VLLM_GPU_MEMORY_UTILIZATION"] == "0.30"
    assert env["VLLM_MAX_NUM_SEQS"] == "64"


@needs_bash
def test_a_rerun_fills_a_limit_missing_from_env(tmp_path):
    env = run(tmp_path, "LLM_MODEL=gemma-4-26b-a4b\n", prev="gemma-4-26b-a4b",
              model="gemma-4-26b-a4b", slot_env=GEMMA)
    assert env["VLLM_GPU_MEMORY_UTILIZATION"] == "0.25"


@needs_bash
def test_an_exported_variable_always_wins(tmp_path):
    env = run(tmp_path, FRESH, prev="", model="gemma-4-26b-a4b", slot_env=GEMMA,
              exported={"VLLM_GPU_MEMORY_UTILIZATION": "0.40"})
    assert env["VLLM_GPU_MEMORY_UTILIZATION"] == "0.40"
    assert env["VLLM_MAX_NUM_SEQS"] == "50"


@needs_bash
def test_only_vllm_keys_are_honoured(tmp_path):
    env = run(tmp_path, FRESH + "GPU_DEVICE_IDS=1\n", prev="", model="gemma-4-26b-a4b",
              slot_env=GEMMA + "GPU_DEVICE_IDS=0\nHF_TOKEN=leak\n")
    assert env["GPU_DEVICE_IDS"] == "1"
    assert "HF_TOKEN" not in env
    assert "WARN: ignoring GPU_DEVICE_IDS" in env["_stdout"]


@needs_bash
def test_comments_blank_lines_and_crlf_are_tolerated(tmp_path):
    env = run(tmp_path, FRESH, prev="", model="gemma-4-26b-a4b",
              slot_env="# comment\r\n\r\nVLLM_MAX_NUM_SEQS = 50  # inline\r\n")
    assert env["VLLM_MAX_NUM_SEQS"] == "50"


@pytest.mark.parametrize("model", sorted(p.parent.name for p in (ROOT / "llm").glob("*/slot.env")))
def test_every_slot_env_sets_only_vllm_keys(model):
    text = (ROOT / "llm" / model / "slot.env").read_text(encoding="utf-8")
    keys = re.findall(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=", text, re.M)
    assert keys, f"llm/{model}/slot.env sets nothing"
    assert all(k.startswith("VLLM_") for k in keys), f"llm/{model}/slot.env: {keys}"


def test_gemma_ships_limits_it_can_start_with():
    """0.10 cannot hold the weights; 0.25 left ~3 requests of KV cache. 0.35 was measured."""
    text = (ROOT / "llm" / "gemma-4-26b-a4b" / "slot.env").read_text(encoding="utf-8")
    fraction = float(re.search(r"^VLLM_GPU_MEMORY_UTILIZATION=([\d.]+)", text, re.M).group(1))
    assert fraction >= 0.35
