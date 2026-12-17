"""Eval records (Mongo-compatible DB) and files (S3-compatible store), with retention purge.

Each record is ``{_id, run_id, created_at, doc}``. ``doc`` is the model as JSON
(``model_dump(mode="json")``): Mongo drops microseconds, so keeping the JSON
makes a save/read round trip exact. Ids are unique; saving an id that belongs to
another run fails.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, get_args
from urllib.parse import quote

from pydantic import BaseModel
from pymongo.errors import DuplicateKeyError

from apps.evals.contracts import Finding, Run, TestCall
from apps.storage.client import build_client, env, storage_bucket

RUNS = "eval_runs"
CALLS = "eval_calls"
FINDINGS = "eval_findings"
PREFIX = "evals/"
RUN_STATUSES = get_args(Run.model_fields["status"].annotation)
_STATUS_FIELDS = ("status", "stop_reason")  # only set_run_status changes these after insert
_MOVES = {
    "awaiting_confirmation": ("running", "stopped", "failed"),
    "running": ("done", "stopped", "failed"),
}
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


class StatusConflict(Exception):
    """The run was not in the expected status (or does not exist)."""


def _check(*values: str) -> None:
    """Reject any ID that could reach outside its own key prefix."""
    for value in values:
        if not isinstance(value, str) or not _ID.fullmatch(value):
            raise ValueError(f"invalid id {value!r}: must match {_ID.pattern}")


class EvalStore:
    def __init__(self, db: Any, s3: Any, bucket: str) -> None:
        self.db = db
        self.s3 = s3
        self.bucket = bucket

    def ensure_indexes(self) -> None:
        self.db[CALLS].create_index("run_id")
        self.db[FINDINGS].create_index("run_id")
        self.db[RUNS].create_index("created_at")

    # --- records ---

    def _save(
        self, coll: str, id_: str, run_id: str, model: BaseModel, insert_only: tuple[str, ...] = ()
    ) -> None:
        _check(run_id, id_)
        doc = model.model_dump(mode="json")
        update: dict[str, Any] = {"$setOnInsert": {"created_at": datetime.now(timezone.utc)}}
        if insert_only:
            update["$set"] = {"run_id": run_id} | {
                f"doc.{k}": v for k, v in doc.items() if k not in insert_only
            }
            update["$setOnInsert"] |= {f"doc.{k}": doc[k] for k in insert_only}
        else:
            update["$set"] = {"run_id": run_id, "doc": doc}
        try:
            self.db[coll].update_one({"_id": id_, "run_id": run_id}, update, upsert=True)
        except DuplicateKeyError:
            raise ValueError(f"{id_!r} already belongs to another run") from None

    def _get(self, coll: str, id_: str, model: type[BaseModel]) -> Any:
        _check(id_)
        record = self.db[coll].find_one({"_id": id_})
        return model.model_validate(record["doc"]) if record else None

    def _list(self, coll: str, run_id: str, model: type[BaseModel]) -> list[Any]:
        _check(run_id)
        records = self.db[coll].find({"run_id": run_id}).sort("created_at", 1)
        return [model.model_validate(r["doc"]) for r in records]

    def save_run(self, run: Run) -> None:
        """Insert or update a run. ``status`` and ``stop_reason`` are written on the
        first save only; afterwards just ``set_run_status`` changes them, so a stale
        copy can never undo a stop.
        """
        self._save(RUNS, run.run_id, run.run_id, run, insert_only=_STATUS_FIELDS)

    def get_run(self, run_id: str) -> Run | None:
        return self._get(RUNS, run_id, Run)

    def save_call(self, call: TestCall) -> None:
        self._save(CALLS, call.call_ref, call.run_id, call)

    def get_call(self, call_ref: str) -> TestCall | None:
        return self._get(CALLS, call_ref, TestCall)

    def list_calls(self, run_id: str) -> list[TestCall]:
        return self._list(CALLS, run_id, TestCall)

    def save_finding(self, finding: Finding) -> None:
        self._save(FINDINGS, finding.finding_id, finding.run_id, finding)

    def list_findings(self, run_id: str) -> list[Finding]:
        return self._list(FINDINGS, run_id, Finding)

    def set_run_status(
        self, run_id: str, expected: str, new: str, stop_reason: str | None = None
    ) -> None:
        """Move a run from ``expected`` to ``new`` in one atomic update.

        Raises ``StatusConflict`` if the run is not currently ``expected``, so a
        caller that loses a race learns it. Nothing is changed in that case.
        Raises ``ValueError`` for a status the Run model does not allow or a move
        that is not allowed (done, stopped and failed are final). A run being purged
        cannot be moved. ``stop_reason`` is only written when given.
        """
        _check(run_id)
        for status in (expected, new):
            if status not in RUN_STATUSES:
                raise ValueError(f"invalid status {status!r}: must be one of {RUN_STATUSES}")
        if new not in _MOVES.get(expected, ()):
            raise ValueError(f"invalid status move {expected!r} -> {new!r}")
        values: dict[str, Any] = {"doc.status": new}
        if stop_reason is not None:
            values["doc.stop_reason"] = stop_reason
        result = self.db[RUNS].update_one(
            {"_id": run_id, "doc.status": expected, "purging": {"$ne": True}}, {"$set": values}
        )
        if result.matched_count != 1:
            raise StatusConflict(f"run {run_id!r} is not {expected!r}")


def mongodb_uri() -> str:
    """Same ``MONGODB_*`` variables and rules as ``apps/api/app/config.py``."""
    user = quote(env("MONGODB_USER", default="admin"), safe="")
    password = quote(env("MONGODB_PASSWORD"), safe="")
    uri = (
        f"mongodb://{user}:{password}@{env('MONGODB_HOST', default='localhost')}"
        f":{env('MONGODB_PORT', default='27017')}/{env('MONGODB_DATABASE', default='voicera')}"
    )
    params = []
    if source := env("MONGODB_AUTH_SOURCE"):
        params.append(f"authSource={source}")
    if mechanism := env("MONGODB_AUTH_MECHANISM"):
        params.append(f"authMechanism={mechanism}")
    return f"{uri}?{'&'.join(params)}" if params else uri


def open_store() -> EvalStore:
    from pymongo import MongoClient

    client = MongoClient(mongodb_uri(), tz_aware=True, serverSelectionTimeoutMS=5000)
    store = EvalStore(client.get_default_database(), build_client(), storage_bucket())
    store.ensure_indexes()
    return store
