"""External-call metadata logging and boundary validation (X-R17)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from loguru import logger

from apps.evals.common import storage as st
from apps.evals.common.extcall_log import external_call
from apps.evals.common.storage import EvalStore
from apps.evals.tests.common.test_storage import FakeDb, FakeS3

BASE = {"run_id": "r1", "service": "target_api", "data_type": "metrics", "bytes_out": 0}
REST = {"bytes_in": 10, "ms": 5, "status": "200"}


@pytest.fixture
def store() -> EvalStore:
    return EvalStore(FakeDb(), FakeS3(), "b")


@pytest.mark.asyncio
async def test_success_records_all_fields(store: EvalStore) -> None:
    async with external_call(store, "run_1", "target_api", "agent_record", 12) as call:
        call.bytes_in, call.status = 34, "200"
    (d,) = store.db[st.EXTCALLS].docs.values()
    assert set(d) == set(BASE) | set(REST) | {"started_at"}
    assert d["run_id"] == "run_1" and d["service"] == "target_api"
    assert (d["data_type"], d["bytes_out"], d["bytes_in"]) == ("agent_record", 12, 34)
    assert d["status"] == "200" and d["ms"] >= 0 and d["started_at"].tzinfo


@pytest.mark.asyncio
async def test_exception_records_class_name_and_reraises(store: EvalStore) -> None:
    with pytest.raises(RuntimeError, match="boom"):
        async with external_call(store, None, "target_api", "metrics", 0):
            raise RuntimeError("boom")
    (d,) = store.db[st.EXTCALLS].docs.values()
    assert d["status"] == "RuntimeError" and d["run_id"] is None


@pytest.mark.asyncio
async def test_save_failure_warns_without_raising() -> None:
    class Broken:
        def log_external_call(self, **_kw) -> None:
            raise OSError("mongodb://secret:pw@host/db")

    lines: list[str] = []
    sink = logger.add(lines.append, level="WARNING")
    try:
        async with external_call(Broken(), "r1", "target_api", "metrics", 0) as call:
            call.status, result = "200", "ok"
    finally:
        logger.remove(sink)
    assert result == "ok" and len(lines) == 1
    assert "OSError" in lines[0] and "secret" not in lines[0]


BAD_FIELDS = [
    {"service": "Target API"},
    {"data_type": "x" * 41},
    {"status": "500 Internal: token=x"},
    {"bytes_out": -1},
    {"ms": True},
    {"run_id": "../bad"},
    {"started_at": datetime(2026, 1, 1)},  # noqa: DTZ001
]


@pytest.mark.parametrize("bad", BAD_FIELDS)
def test_log_external_call_rejects_invalid_fields(store: EvalStore, bad: dict) -> None:
    with pytest.raises(ValueError):
        store.log_external_call(
            **(BASE | REST | {"started_at": datetime.now(timezone.utc)} | bad)
        )
    assert store.db[st.EXTCALLS].docs == {}
