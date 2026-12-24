"""Eval storage and the purge command, against small in-memory fakes (no network)."""

from __future__ import annotations

import argparse
import io
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from pymongo.errors import DuplicateKeyError, PyMongoError

from apps.evals.common import cli
from apps.evals.common import storage as st
from apps.evals.common.storage import EvalStore, PurgeResult, StatusConflict
from apps.evals.contracts import Finding, Run, TestCall

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "contracts"
BUCKET = "b"


def sample(model, name, **changes):
    data = json.loads((FIXTURES / name).read_text()) | changes
    return model.model_validate(data)


class FakeColl:
    def __init__(self):
        self.docs: dict[str, dict] = {}
        self.indexes: list = []

    @staticmethod
    def _get(rec, path):
        for part in path.split("."):
            rec = rec.get(part)
            if rec is None:
                return None
        return rec

    def _match(self, rec, flt):
        for path, want in flt.items():
            if path == "$or":
                if not any(self._match(rec, sub) for sub in want):
                    return False
                continue
            have = self._get(rec, path)
            if isinstance(want, dict):
                if "$lt" in want and not have < want["$lt"]:
                    return False
                if "$ne" in want and have == want["$ne"]:
                    return False
            elif have != want:
                return False
        return True

    def update_one(self, flt, update, upsert=False):
        rec = next((r for r in self.docs.values() if self._match(r, flt)), None)
        if rec is None:
            if not upsert:
                return SimpleNamespace(matched_count=0)
            if flt["_id"] in self.docs:
                raise DuplicateKeyError("E11000 duplicate key")
            rec = self.docs[flt["_id"]] = {"_id": flt["_id"]}
            self._assign(rec, update.get("$setOnInsert", {}))
        self._assign(rec, update.get("$set", {}))
        for path, step in update.get("$inc", {}).items():
            rec[path] = rec.get(path, 0) + step
        return SimpleNamespace(matched_count=1)

    @staticmethod
    def _assign(rec, values):
        for path, value in values.items():
            *head, last = path.split(".")
            target = rec
            for part in head:
                target = target.setdefault(part, {})
            target[last] = value

    def find_one(self, flt):
        return self.docs.get(flt["_id"]) if isinstance(flt["_id"], str) else None

    def find(self, flt):
        return _Cursor(r for r in self.docs.values() if self._match(r, flt))

    def delete_many(self, flt):
        before = len(self.docs)
        self.docs = {k: r for k, r in self.docs.items() if not self._match(r, flt)}
        return SimpleNamespace(deleted_count=before - len(self.docs))

    def delete_one(self, flt):
        self.docs.pop(flt["_id"], None)

    def insert_one(self, doc):
        self.docs[f"__id_{len(self.docs)}"] = dict(doc)

    def count_documents(self, flt):
        return sum(1 for r in self.docs.values() if self._match(r, flt))

    def create_index(self, key):
        self.indexes.append(key)


class _Cursor(list):
    def sort(self, key, _direction):
        return sorted(self, key=lambda r: r[key])


class FakeDb(dict):
    def __missing__(self, name):
        self[name] = FakeColl()
        return self[name]


class FakeS3:
    def __init__(self, fail_prefix=None):
        self.objects: dict[str, bytes] = {}
        self.fail_prefix = fail_prefix

    def put_object(self, Bucket, Key, Body, ContentType, **kw):
        self.objects[Key] = Body

    def get_object(self, Bucket, Key):
        return {"Body": io.BytesIO(self.objects[Key])}

    def get_paginator(self, _name):
        return self

    def paginate(self, Bucket, Prefix):
        keys = sorted(k for k in self.objects if k.startswith(Prefix))
        return [{"Contents": [{"Key": k} for k in keys[i : i + 2]]} for i in range(0, len(keys), 2)]

    def delete_objects(self, Bucket, Delete):
        keys = [o["Key"] for o in Delete["Objects"]]
        if self.fail_prefix and keys[0].startswith(self.fail_prefix):
            return {"Errors": [{"Key": k} for k in keys]}
        for k in keys:
            del self.objects[k]
        return {}


@pytest.fixture
def store():
    return EvalStore(FakeDb(), FakeS3(), BUCKET)


def now_minus(days):
    return datetime.now(timezone.utc) - timedelta(days=days)


CUTOFF_DAYS, STUCK_DAYS = 30, 60


def purge(store, **kw):
    return store.purge(now_minus(CUTOFF_DAYS), now_minus(STUCK_DAYS), **kw)


def add_run(store, run_id, age_days, status="done"):
    store.save_run(sample(Run, "run.json", run_id=run_id, status=status))
    store.db[st.RUNS].docs[run_id]["created_at"] = datetime.now(timezone.utc) - timedelta(
        days=age_days
    )
    store.save_call(sample(TestCall, "test_call.json", call_ref=f"{run_id}-c1", run_id=run_id))
    store.save_finding(sample(Finding, "finding.json", finding_id=f"{run_id}-f1", run_id=run_id))
    for i in range(3):  # more than one page
        store.put_file(run_id, f"{run_id}-c1", f"f{i}.bin", b"x", "application/octet-stream")


def test_save_and_read_back_each_model(store):
    run = sample(Run, "run.json")
    call = sample(TestCall, "test_call.json")
    finding = sample(Finding, "finding.json")
    store.save_run(run)
    store.save_call(call)
    store.save_finding(finding)
    assert store.get_run(run.run_id) == run
    assert store.get_call(call.call_ref) == call
    assert store.list_calls(run.run_id) == [call]
    assert store.list_findings(run.run_id) == [finding]
    assert store.get_run("nope") is None


def test_save_twice_updates_and_keeps_first_created_at(store):
    store.save_run(sample(Run, "run.json", status="running", started_by="a@x.com"))
    first = store.db[st.RUNS].docs["run_001"]["created_at"]
    store.save_run(sample(Run, "run.json", status="done", started_by="b@x.com"))
    assert store.get_run("run_001").started_by == "b@x.com"
    assert store.db[st.RUNS].docs["run_001"]["created_at"] == first


def test_listing_is_by_run_id(store):
    for rid in ("a", "b"):
        store.save_run(sample(Run, "run.json", run_id=rid))
    store.save_call(sample(TestCall, "test_call.json", call_ref="a1", run_id="a"))
    store.save_call(sample(TestCall, "test_call.json", call_ref="b1", run_id="b"))
    assert [c.call_ref for c in store.list_calls("a")] == ["a1"]


def test_status_change_from_the_wrong_state_fails(store):
    store.save_run(sample(Run, "run.json", status="awaiting_confirmation"))
    with pytest.raises(StatusConflict):
        store.set_run_status("run_001", "running", "done")
    assert store.get_run("run_001").status == "awaiting_confirmation"
    store.set_run_status("run_001", "awaiting_confirmation", "stopped", "too slow")
    run = store.get_run("run_001")
    assert (run.status, run.stop_reason) == ("stopped", "too slow")
    with pytest.raises(StatusConflict):
        store.set_run_status("missing", "running", "done")


def test_save_run_never_undoes_a_status_change(store):
    store.save_run(sample(Run, "run.json", status="awaiting_confirmation"))
    store.set_run_status("run_001", "awaiting_confirmation", "running")
    store.set_run_status("run_001", "running", "stopped", "too slow")
    stale = sample(Run, "run.json", status="running", stop_reason=None, started_by="other@example.com")
    store.save_run(stale)
    run = store.get_run("run_001")
    assert (run.status, run.stop_reason) == ("stopped", "too slow")
    assert run.started_by == "other@example.com"


def test_set_run_status_rejects_unknown_status(store):
    store.save_run(sample(Run, "run.json", status="running"))
    for expected, new in (("running", "bogus"), ("bogus", "done")):
        with pytest.raises(ValueError):
            store.set_run_status("run_001", expected, new)
    assert store.get_run("run_001").status == "running"


@pytest.mark.parametrize("bad", ["", ".x", "../x", "a/b", "a b", "a\n", "-x"])
def test_bad_ids_are_rejected(store, bad):
    with pytest.raises(ValueError):
        store.put_file(bad, "c", "n", b"", "t")
    with pytest.raises(ValueError):
        store.put_file("r", bad, "n", b"", "t")
    with pytest.raises(ValueError):
        store.put_file("r", "c", bad, b"", "t")
    with pytest.raises(ValueError):
        store.save_run(sample(Run, "run.json", run_id=bad))
    assert store.s3.objects == {}


def test_file_round_trip_and_uri_checks(store):
    store.save_run(sample(Run, "run.json", run_id="r1"))
    uri = store.put_file("r1", "c1", "a.wav", b"data", "audio/wav")
    assert uri == "s3://b/evals/r1/c1/a.wav"
    assert store.get_file(uri) == b"data"
    store.s3.objects["other/x"] = b"secret"
    for bad in ("s3://b/other/x", "s3://other-bucket/evals/r1/c1/a.wav", "https://b/evals/x"):
        with pytest.raises(ValueError):
            store.get_file(bad)


def test_purge_deletes_old_keeps_new_and_running(store):
    add_run(store, "old", 100)
    add_run(store, "new", 1)
    add_run(store, "busy", 40, status="running")
    assert purge(store) == PurgeResult(1, 0, 3)
    assert store.get_run("old") is None
    assert store.list_calls("old") == [] and store.list_findings("old") == []
    assert not [k for k in store.s3.objects if k.startswith("evals/old/")]
    for kept in ("new", "busy"):
        assert store.get_run(kept) and store.list_calls(kept) and store.list_findings(kept)
        assert len([k for k in store.s3.objects if k.startswith(f"evals/{kept}/")]) == 3


def test_purge_keeps_records_when_file_deletion_fails(store):
    add_run(store, "bad", 100)
    add_run(store, "good", 100)
    store.s3.fail_prefix = "evals/bad/"
    assert purge(store) == PurgeResult(1, 1, 3)
    assert store.get_run("bad") and store.list_calls("bad") and store.list_findings("bad")
    assert store.get_run("good") is None
    store.s3.fail_prefix = None
    assert purge(store) == PurgeResult(1, 0, 3)
    assert store.get_run("bad") is None


def test_purge_continues_when_record_delete_fails(store, monkeypatch):
    add_run(store, "bad", 100)
    add_run(store, "good", 100)
    real = FakeColl.delete_many

    def flaky(self, flt):
        if flt.get("run_id") == "bad":
            raise PyMongoError("down")
        return real(self, flt)

    monkeypatch.setattr(FakeColl, "delete_many", flaky)
    result = purge(store)
    assert (result.runs_purged, result.runs_failed) == (1, 1)
    assert store.get_run("bad") and store.get_run("good") is None


def test_purge_does_not_touch_a_run_whose_id_is_a_prefix(store):
    add_run(store, "r1", 100)
    add_run(store, "r10", 1)
    purge(store)
    assert len([k for k in store.s3.objects if k.startswith("evals/r10/")]) == 3


def test_dry_run_deletes_nothing(store):
    add_run(store, "old", 100)
    result = purge(store, dry_run=True)
    assert result == PurgeResult(1, 0, 3)
    assert store.get_run("old") and store.list_calls("old") and len(store.s3.objects) == 3


def test_stuck_running_run_is_purged_but_recent_running_kept(store):
    add_run(store, "stuck", 100, status="running")
    add_run(store, "busy", 40, status="running")
    assert purge(store) == PurgeResult(1, 0, 3)
    assert store.get_run("stuck") is None and store.get_run("busy")


def test_lost_claim_skips_the_run(store, monkeypatch):
    add_run(store, "old", 100)
    monkeypatch.setattr(FakeColl, "update_one", lambda self, flt, upd, upsert=False: SimpleNamespace(matched_count=0))
    assert purge(store) == PurgeResult(0, 0, 0)
    assert store.get_run("old") and store.list_calls("old") and len(store.s3.objects) == 3


def test_claimed_run_cannot_change_status(store):
    add_run(store, "r", 100, status="running")
    store.db[st.RUNS].docs["r"]["purging"] = True
    with pytest.raises(StatusConflict):
        store.set_run_status("r", "running", "done")


def test_purge_claims_and_retries_a_failed_run(store):
    add_run(store, "bad", 100)
    store.s3.fail_prefix = "evals/bad/"
    assert purge(store).runs_failed == 1
    assert store.db[st.RUNS].docs["bad"]["purging"] is True
    store.s3.fail_prefix = None
    store.db[st.RUNS].docs["bad"]["doc"]["status"] = "running"  # even if it looks running again
    assert purge(store) == PurgeResult(1, 0, 3)
    assert store.get_run("bad") is None


def test_dry_run_writes_nothing(store):
    add_run(store, "old", 100)
    purge(store, dry_run=True)
    assert "purging" not in store.db[st.RUNS].docs["old"]


def test_other_run_cannot_save_an_existing_id(store):
    for rid in ("r1", "r2"):
        store.save_run(sample(Run, "run.json", run_id=rid))
    call = sample(TestCall, "test_call.json", run_id="r1")
    finding = sample(Finding, "finding.json", run_id="r1")
    store.save_call(call)
    store.save_finding(finding)
    before = {c: dict(store.db[c].docs) for c in (st.CALLS, st.FINDINGS)}
    with pytest.raises(ValueError, match="already belongs to another run"):
        store.save_call(call.model_copy(update={"run_id": "r2"}))
    with pytest.raises(ValueError, match="already belongs to another run"):
        store.save_finding(finding.model_copy(update={"run_id": "r2"}))
    assert {c: store.db[c].docs for c in before} == before
    assert store.list_calls("r1") == [call] and store.list_findings("r1") == [finding]
    assert store.list_calls("r2") == [] and store.list_findings("r2") == []


def test_non_string_ids_are_rejected(store):
    bad = {"$ne": "x"}
    for fn, args in (
        (store.get_run, (bad,)),
        (store.get_call, (bad,)),
        (store.list_calls, (bad,)),
        (store.list_findings, (bad,)),
        (store.set_run_status, (bad, "running", "done")),
    ):
        with pytest.raises(ValueError):
            fn(*args)


def test_invalid_status_moves_are_rejected(store):
    store.save_run(sample(Run, "run.json", status="done"))
    with pytest.raises(ValueError):
        store.set_run_status("run_001", "done", "running")
    with pytest.raises(ValueError):
        store.set_run_status("run_001", "awaiting_confirmation", "done")
    assert store.get_run("run_001").status == "done"


def test_status_move_without_reason_keeps_existing_reason(store):
    store.save_run(sample(Run, "run.json", status="running"))
    store.db[st.RUNS].docs["run_001"]["doc"]["stop_reason"] = "earlier"
    store.set_run_status("run_001", "running", "failed")
    assert store.get_run("run_001").stop_reason == "earlier"


@pytest.mark.parametrize(
    "uri",
    [
        "s3://b/evals/../uploads/x",
        "s3://b/evals/a//b",
        "s3://b/evals/a/b",
        "s3://b/evals/a/b/c/d",
        "s3://other/evals/a/b/c",
        "s3://b/evals/a/b/c?x=1",
        "s3://b/evals/a/b/c#f",
        "s3://b/evals/a/b/c;p",
    ],
)
def test_get_file_rejects_non_canonical_uris(store, uri):
    with pytest.raises(ValueError):
        store.get_file(uri)


def test_mongodb_uri_encodes_credentials(monkeypatch):
    for key in ("MONGODB_AUTH_SOURCE", "MONGODB_AUTH_MECHANISM", "MONGODB_HOST", "MONGODB_PORT"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("MONGODB_USER", "us@r")
    monkeypatch.setenv("MONGODB_PASSWORD", "p:/?#w")
    monkeypatch.setenv("MONGODB_DATABASE", "d")
    assert st.mongodb_uri() == "mongodb://us%40r:p%3A%2F%3F%23w@localhost:27017/d"
    monkeypatch.setenv("MONGODB_AUTH_MECHANISM", "SCRAM-SHA-256")
    assert st.mongodb_uri().endswith("/d?authMechanism=SCRAM-SHA-256")


@pytest.mark.parametrize(("failed", "code"), [(0, 0), (2, 1)])
def test_purge_command_exit_codes(monkeypatch, capsys, failed, code):
    calls = []

    class Fake:
        def purge(self, cutoff, stuck_cutoff, dry_run=False):
            calls.append((cutoff, dry_run))
            assert stuck_cutoff < cutoff
            return PurgeResult(3, failed, 9)

    monkeypatch.setattr(st, "open_store", Fake)
    args = argparse.Namespace(dry_run=True)
    assert cli.purge(args) == code
    assert calls[0][1] is True
    out = capsys.readouterr().out
    assert "Would purge 3 runs" in out and "0 call-log entries" in out


def test_purge_extcalls_by_age_and_dry_run(store):
    for run_id, age in (("r1", 100), (None, 100), ("r2", 1)):
        store.log_external_call(
            run_id=run_id, service="target_api", data_type="metrics",
            bytes_out=0, bytes_in=1, started_at=now_minus(age), ms=1, status="200",
        )
    assert purge(store, dry_run=True) == PurgeResult(0, 0, 0, 2)
    assert len(store.db[st.EXTCALLS].docs) == 3
    assert purge(store) == PurgeResult(0, 0, 0, 2)
    assert [d["run_id"] for d in store.db[st.EXTCALLS].docs.values()] == ["r2"]


def test_ensure_indexes_creates_extcalls_index(store):
    store.ensure_indexes()
    assert [("run_id", 1), ("started_at", 1)] in store.db[st.EXTCALLS].indexes


def test_writes_for_a_missing_run_are_refused(store):
    with pytest.raises(StatusConflict, match="not open"):
        store.save_call(sample(TestCall, "test_call.json"))
    with pytest.raises(StatusConflict, match="not open"):
        store.save_finding(sample(Finding, "finding.json"))
    with pytest.raises(StatusConflict, match="not open"):
        store.put_file("run_001", "c1", "a.bin", b"x", "t")
    assert store.s3.objects == {}


def test_writes_for_a_purging_run_are_refused(store):
    store.save_run(sample(Run, "run.json"))
    store.db[st.RUNS].docs["run_001"]["purging"] = True
    with pytest.raises(StatusConflict, match="not open"):
        store.save_call(sample(TestCall, "test_call.json"))
    with pytest.raises(StatusConflict, match="not open"):
        store.put_file("run_001", "c1", "a.bin", b"x", "t")
    assert store.s3.objects == {}


def test_purge_run_listing_error_is_a_failure_not_a_crash(store, monkeypatch):
    def boom(flt):
        raise PyMongoError("down")

    monkeypatch.setattr(store.db[st.RUNS], "find", boom)
    assert purge(store) == PurgeResult(0, 1, 0, 0)


def test_mongodb_uri_quotes_credentials_and_adds_auth_params(monkeypatch):
    for k in ("HOST", "PORT", "USER", "PASSWORD", "DATABASE", "AUTH_SOURCE", "AUTH_MECHANISM"):
        monkeypatch.delenv(f"MONGODB_{k}", raising=False)
    monkeypatch.setenv("MONGODB_PASSWORD", "p@ss/w:rd")
    assert st.mongodb_uri() == "mongodb://admin:p%40ss%2Fw%3Ard@localhost:27017/voicera"
    monkeypatch.setenv("MONGODB_USER", "u@x")
    monkeypatch.setenv("MONGODB_AUTH_SOURCE", "admin")
    monkeypatch.setenv("MONGODB_AUTH_MECHANISM", "SCRAM-SHA-256")
    assert st.mongodb_uri() == (
        "mongodb://u%40x:p%40ss%2Fw%3Ard@localhost:27017/voicera"
        "?authSource=admin&authMechanism=SCRAM-SHA-256"
    )


def test_purge_call_log_error_does_not_fail_the_runs(store, monkeypatch):
    add_run(store, "old", 100)

    def boom(flt):
        raise PyMongoError("down")

    monkeypatch.setattr(store.db[st.EXTCALLS], "delete_many", boom)
    assert purge(store) == PurgeResult(1, 0, 3, 0)


def test_claim_call_counts_up_to_limit(store):
    store.save_run(sample(Run, "run.json", status="running"))
    assert [store.claim_call("run_001", 2) for _ in range(3)] == [True, True, False]


def test_claim_call_missing_run_is_false(store):
    assert store.claim_call("nope", 5) is False


def test_save_run_keeps_calls_made(store):
    run = sample(Run, "run.json", status="running")
    store.save_run(run)
    assert store.claim_call("run_001", 5) is True
    store.save_run(run)
    assert [store.claim_call("run_001", 2) for _ in range(2)] == [True, False]


def test_claim_call_refuses_stopped_run(store):
    store.save_run(sample(Run, "run.json", status="running"))
    store.set_run_status("run_001", "running", "stopped", stop_reason="x")
    assert store.claim_call("run_001", 5) is False


def test_claim_call_refuses_purging_run(store):
    store.save_run(sample(Run, "run.json", status="running"))
    store.db["eval_runs"].update_one({"_id": "run_001"}, {"$set": {"purging": True}})
    assert store.claim_call("run_001", 5) is False
