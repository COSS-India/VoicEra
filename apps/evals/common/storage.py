"""Eval records (Mongo-compatible DB) and files (S3-compatible store), with retention purge.

Each record is ``{_id, run_id, created_at, doc}``. ``doc`` is the model as JSON
(``model_dump(mode="json")``): Mongo drops microseconds, so keeping the JSON
makes a save/read round trip exact.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any, NamedTuple, get_args
from urllib.parse import quote, urlparse

from pydantic import BaseModel
from pymongo.errors import PyMongoError

from apps.evals.contracts import Finding, Run, TestCall
from apps.storage.client import (
    STORAGE_ERRORS,
    build_client,
    describe_storage_error,
    env,
    storage_bucket,
)
from apps.storage.sse import sse_put_args

logger = logging.getLogger(__name__)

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


class PurgeResult(NamedTuple):
    runs_purged: int
    runs_failed: int
    files_deleted: int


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

    @staticmethod
    def _key(run_id: str, id_: str) -> str:
        """Calls and findings are keyed per run, so equal ids in two runs never collide."""
        _check(run_id, id_)
        return f"{run_id}/{id_}"

    def _save(
        self, coll: str, id_: str, run_id: str, model: BaseModel, insert_only: tuple[str, ...] = ()
    ) -> None:
        _check(run_id)
        doc = model.model_dump(mode="json")
        update: dict[str, Any] = {"$setOnInsert": {"created_at": datetime.now(timezone.utc)}}
        if insert_only:
            update["$set"] = {"run_id": run_id} | {
                f"doc.{k}": v for k, v in doc.items() if k not in insert_only
            }
            update["$setOnInsert"] |= {f"doc.{k}": doc[k] for k in insert_only}
        else:
            update["$set"] = {"run_id": run_id, "doc": doc}
        self.db[coll].update_one({"_id": id_}, update, upsert=True)

    def _get(self, coll: str, id_: str, model: type[BaseModel]) -> Any:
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
        _check(run_id)
        return self._get(RUNS, run_id, Run)

    def save_call(self, call: TestCall) -> None:
        self._save(CALLS, self._key(call.run_id, call.call_ref), call.run_id, call)

    def get_call(self, run_id: str, call_ref: str) -> TestCall | None:
        return self._get(CALLS, self._key(run_id, call_ref), TestCall)

    def list_calls(self, run_id: str) -> list[TestCall]:
        return self._list(CALLS, run_id, TestCall)

    def save_finding(self, finding: Finding) -> None:
        self._save(
            FINDINGS, self._key(finding.run_id, finding.finding_id), finding.run_id, finding
        )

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

    # --- files ---

    def put_file(
        self, run_id: str, call_ref: str, name: str, data: bytes, content_type: str
    ) -> str:
        _check(run_id, call_ref, name)
        key = f"{PREFIX}{run_id}/{call_ref}/{name}"
        self.s3.put_object(
            Bucket=self.bucket, Key=key, Body=data, ContentType=content_type, **sse_put_args()
        )
        return f"s3://{self.bucket}/{key}"

    def get_file(self, uri: str) -> bytes:
        parsed = urlparse(uri)
        key = parsed.path[1:]
        parts = key.split("/")
        if (
            parsed.scheme != "s3"
            or parsed.netloc != self.bucket
            or parsed.params
            or parsed.query
            or parsed.fragment
            or len(parts) != 4
            or parts[0] != PREFIX.rstrip("/")
        ):
            raise ValueError(f"not an evals file in this bucket: {uri!r}")
        _check(*parts[1:])
        return self.s3.get_object(Bucket=self.bucket, Key=key)["Body"].read()

    # --- retention ---

    def _purge_files(self, run_id: str, dry_run: bool) -> int:
        count = 0
        pages = self.s3.get_paginator("list_objects_v2").paginate(
            Bucket=self.bucket, Prefix=f"{PREFIX}{run_id}/"
        )
        for page in pages:
            objects = [{"Key": o["Key"]} for o in page.get("Contents", [])]
            if not objects:
                continue
            if not dry_run:
                reply = self.s3.delete_objects(
                    Bucket=self.bucket, Delete={"Objects": objects, "Quiet": True}
                )
                if reply.get("Errors"):
                    raise RuntimeError(f"could not delete {len(reply['Errors'])} files")
            count += len(objects)
        return count

    def purge(self, cutoff: datetime, stuck_cutoff: datetime, dry_run: bool = False) -> PurgeResult:
        """Delete runs created before ``cutoff``, with their records and files.

        A run still ``running`` is purged only once created before ``stuck_cutoff``
        (presumed crashed). Each run is claimed first (``purging: True``, outside
        ``doc``), so it can no longer change status; a run whose claim is lost is
        skipped. Files go next. If anything fails the record stays claimed and the
        next purge retries it. A dry run claims and deletes nothing and counts.
        """
        eligible = {
            "created_at": {"$lt": cutoff},
            "$or": [
                {"doc.status": {"$ne": "running"}},
                {"created_at": {"$lt": stuck_cutoff}},
                {"purging": True},
            ],
        }
        purged = failed = files = 0
        for run_id in [r["_id"] for r in self.db[RUNS].find(eligible)]:
            try:
                _check(run_id)
                if not dry_run:
                    claim = self.db[RUNS].update_one({"_id": run_id, **eligible}, {"$set": {"purging": True}})
                    if claim.matched_count != 1:
                        continue
                files += self._purge_files(run_id, dry_run)
            except (*STORAGE_ERRORS, PyMongoError, ValueError, RuntimeError) as exc:
                logger.error("Purge of run %r failed: %s", run_id, describe_storage_error(exc))
                failed += 1
                continue
            if not dry_run:
                try:
                    self.db[CALLS].delete_many({"run_id": run_id})
                    self.db[FINDINGS].delete_many({"run_id": run_id})
                    self.db[RUNS].delete_one({"_id": run_id})
                except PyMongoError as exc:
                    logger.error("Purge of run %r records failed: %s", run_id, exc)
                    failed += 1
                    continue
            purged += 1
        return PurgeResult(purged, failed, files)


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
