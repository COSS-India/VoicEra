"""Opt-in test against a real staging API. Run with ``-m staging`` and EVAL_STAGING_TARGET.

EVAL_STAGING_TARGET is a target_id on the committed allow-list. EVAL_ORG_ID must
be set, and the org needs a ``voicera_target.<target_id>`` token.
"""

from __future__ import annotations

import os

import pytest

from apps.evals.common.config import load_config
from apps.evals.common.storage import open_store
from apps.evals.common.target_client import TargetClient

pytestmark = [
    pytest.mark.staging,
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not os.environ.get("EVAL_STAGING_TARGET"),
        reason="set EVAL_STAGING_TARGET to a target_id on the allow-list",
    ),
]


async def test_register_web_call_on_staging() -> None:
    async with await TargetClient.open(
        os.environ["EVAL_STAGING_TARGET"], load_config(), store=open_store()
    ) as client:
        assert client.agent["agent_category"] == "websocket"
        assert await client.register_web_call()
