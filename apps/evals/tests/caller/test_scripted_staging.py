"""Opt-in test against a real staging agent. Run with ``-m staging`` and EVAL_STAGING_TARGET.

EVAL_STAGING_TARGET is a target_id on the committed allow-list. EVAL_ORG_ID must
be set, and the org needs a ``voicera_target.<target_id>`` token plus a
``sarvam`` provider auth. This places ONE real call, which costs provider credit.
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest

from apps.evals.caller.place_call import CallSetup, place_call
from apps.evals.caller.scripted import ScriptedCaller
from apps.evals.caller.tts import open_tts
from apps.evals.common.config import load_config, run_versions
from apps.evals.common.safety import InstanceSlots
from apps.evals.common.storage import open_store
from apps.evals.contracts import Run, Scenario
from apps.evals.contracts.scenario import ExpectedAnswer, ScenarioTurn

pytestmark = [
    pytest.mark.staging,
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not os.environ.get("EVAL_STAGING_TARGET"),
        reason="set EVAL_STAGING_TARGET to a target_id on the allow-list",
    ),
]


async def test_scripted_call_on_staging(tmp_path: Path) -> None:
    config = load_config()
    target = config.allowlist.find(os.environ["EVAL_STAGING_TARGET"])
    assert target is not None
    store = open_store()
    scenario = Scenario(
        id="staging-scripted-smoke",
        version=1,
        description="One-turn Marathi scripted caller smoke test on staging.",
        language="mr",
        caller_mode="scripted",
        tags=["staging"],
        max_duration_s=90,
        turns=[
            ScenarioTurn(
                text="नमस्कार, माझ्या सोयाबीनच्या पिकावर कीड लागली आहे, काय उपाय करू?",
                start="after_bot_stops",
            )
        ],
        expected_answer=ExpectedAnswer(
            topic="pest",
            subject="soybean",
            must_contain=[],
            must_not_contain=[],
            source_passage_id="staging-smoke",
        ),
        rules=[],
    )
    run_id = f"staging-{uuid.uuid4().hex[:12]}"
    store.save_run(
        Run(
            run_id=run_id,
            targets=[target],
            scenario_versions={scenario.id: str(scenario.version)},
            language="mr",
            kind="suite",
            started_by="staging-test",
            status="running",
            versions=run_versions(config),
            seeds={},
            target_snapshots={},
            calibration_passed_at=None,
        )
    )
    setup = CallSetup(store=store, config=config, slots=InstanceSlots(1))
    call_returned = False
    try:
        tts = await open_tts(
            config.thresholds.caller, scenario.language, setup=setup, run_id=run_id
        )
        caller = await ScriptedCaller.prepare(
            scenario, audio_root=tmp_path, settings=config.thresholds.caller, tts=tts
        )
        result = await place_call(
            scenario, target, run_id, "clean", None, caller=caller, setup=setup
        )
        call_returned = True
        assert (result.status, result.end_reason) == ("valid", "scenario_end")
    finally:
        store.set_run_status(run_id, "running", "done" if call_returned else "failed")
