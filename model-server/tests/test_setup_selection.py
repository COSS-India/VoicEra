"""setup.sh must offer the models, not assume them.

The requirement is that installing picks a model per slot from what is actually
in the repo. That regressed once already -- setup.sh asked "Enable STT? yes/no"
and then hardcoded `indic-conformer` -- so it is pinned here.

The menu is built by listing folders rather than parsing models.yaml, which
means adding a model folder makes it appear with no other edit. Everything below
checks the pieces that make that true.
"""
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import find_setup
import yaml

ROOT = Path(__file__).resolve().parent.parent
SETUP = find_setup()
SLOTS = ("stt", "tts", "llm", "lid")

needs_setup = pytest.mark.skipif(SETUP is None, reason="setup.sh not in this checkout")


def setup_source() -> str:
    # The repo may be checked out with CRLF on Windows; this is a shell script.
    return SETUP.read_text(encoding="utf-8").replace("\r\n", "\n")


@needs_setup
@pytest.mark.parametrize("slot", SLOTS)
def test_setup_offers_a_choice_for_every_slot(slot):
    assert re.search(rf"pick_model {slot}\b", setup_source()), (
        f"setup.sh never calls pick_model for the {slot} slot, so the user "
        f"cannot choose which {slot.upper()} model to host"
    )


@needs_setup
def test_the_menu_is_built_from_folders_not_a_hardcoded_list():
    src = setup_source()
    assert "list_slot_models()" in src, "the folder-listing helper is gone"

    # What matters is that the menu comes from the filesystem, not that the path
    # is spelled a particular way -- setup.sh has lived at the repo root
    # ("model-server/$1") and inside model-server ("$MS_DIR/$1"), and pinning
    # either spelling turns a move into a false failure.
    helper = src[src.index("list_slot_models()"):]
    helper = helper[:helper.index("\n}")]
    assert "find" in helper or "ls" in helper, \
        "list_slot_models no longer reads the filesystem"
    assert "$1" in helper or "$slot" in helper, \
        "list_slot_models ignores the slot it was asked about"
    assert "-type d" in helper, \
        "list_slot_models no longer lists directories -- one folder is one model"


@needs_setup
@pytest.mark.parametrize("slot", SLOTS)
def test_no_model_id_is_assigned_without_asking(slot):
    """`STT_SEL="indic-conformer"` is the exact regression this guards."""
    for match in re.finditer(rf'{slot.upper()}_SEL=("?)([a-z0-9][\w.-]*)\1', setup_source()):
        value = match.group(2)
        assert value in {"__ask__", "yes", "no"} or value.startswith("$"), (
            f"setup.sh assigns {slot.upper()}_SEL={value!r} directly; "
            f"the model must come from the menu or the environment"
        )


@needs_setup
def test_selected_model_reaches_both_env_and_profiles():
    """The choice has to drive what Compose starts and what the gateway believes."""
    src = setup_source()
    for var in ("STT_MODEL", "TTS_MODEL", "LLM_MODEL", "LID_MODEL", "COMPOSE_PROFILES"):
        # Either writer counts. This looked for the literal sed expression
        # `^VAR=.*`, which tied the test to the mechanism rather than to the
        # requirement -- and the mechanism was the thing that turned out to be
        # wrong: a replace-only sed silently did nothing when the key was
        # absent from .env.
        assert re.search(rf"set_env\s+{var}\b|\^{var}=\.\*", src), \
            f"setup.sh never writes {var} into model-server/.env"


# ---------------------------------------------------------------- fetch.sh

def ready_models() -> list[tuple[str, str]]:
    raw = yaml.safe_load((ROOT / "models.yaml").read_text(encoding="utf-8"))
    return [(kind, e["id"]) for kind in SLOTS
            for e in raw.get(kind) or [] if e["status"] == "ready"]


@pytest.mark.parametrize(("kind", "model_id"), ready_models())
def test_weight_fetchers_are_runnable(kind, model_id):
    """A model that needs weights ships its own fetch.sh, so setup.sh stays free
    of per-model download steps. Optional -- but broken is not allowed."""
    fetch = ROOT / kind / model_id / "fetch.sh"
    if not fetch.is_file():
        return
    if shutil.which("bash"):
        out = subprocess.run(["bash", "-n", str(fetch)], capture_output=True, text=True)
        assert out.returncode == 0, f"{kind}/{model_id}/fetch.sh does not parse:\n{out.stderr}"
    body = fetch.read_text(encoding="utf-8")
    assert "$(dirname" in body or "${BASH_SOURCE" in body, (
        f"{kind}/{model_id}/fetch.sh must resolve paths from its own location, "
        "or it downloads into whatever directory happened to be current"
    )


@needs_setup
def test_setup_runs_the_model_s_own_fetcher():
    assert "fetch.sh" in setup_source(), \
        "setup.sh no longer runs the selected model's fetch.sh"


@needs_setup
def test_setup_lets_cpu_hosts_skip_nvidia_for_lid():
    """LID is CPU; requiring nvidia-smi for every non-empty profile blocked
    LID-only installs on machines without a GPU."""
    src = setup_source()
    assert "MODEL_SERVER_DEVICE" in src, \
        "setup.sh never offers cpu|gpu host compute"
    assert 'MODEL_SERVER_DEVICE:-gpu}" = "gpu"' in src, \
        "setup.sh no longer gates the NVIDIA check on MODEL_SERVER_DEVICE=gpu"
    assert "STT/TTS/LLM need MODEL_SERVER_DEVICE=gpu" in src, \
        "setup.sh no longer rejects GPU slots on a CPU host"
