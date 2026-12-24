"""Opt-in test against a real staging API. Run with ``-m staging`` and EVAL_STAGING_TARGET.

EVAL_STAGING_TARGET is the path to a Target JSON file. The target must be on the
allow-list, EVAL_ORG_ID must be set, and the org needs a ``voicera_target.<target_id>`` token.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from apps.evals.common.config import load_config
from apps.evals.common.target_client import TargetClient
from apps.evals.contracts import Target

pytestmark = [
    pytest.mark.staging,
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not os.environ.get("EVAL_STAGING_TARGET"),
        reason="set EVAL_STAGING_TARGET to a target JSON file",
    ),
]


async def test_register_web_call_on_staging() -> None:
    path = Path(os.environ["EVAL_STAGING_TARGET"])
    target = Target.model_validate_json(path.read_text(encoding="utf-8"))
    async with await TargetClient.open(target, load_config()) as client:
        assert client.agent["agent_category"] == "websocket"
        assert await client.register_web_call()
