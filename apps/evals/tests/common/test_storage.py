"""Eval storage and the purge command, against small in-memory fakes (no network)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from pymongo.errors import DuplicateKeyError

from apps.evals.common import storage as st
from apps.evals.common.storage import EvalStore, StatusConflict
from apps.evals.contracts import Finding, Run, TestCall

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "contracts"
BUCKET = "b"


def sample(model, name, **changes):
    data = json.loads((FIXTURES / name).read_text()) | changes
    return model.model_validate(data)


class FakeColl:
    def __init__(self):
        self.docs: dict[str, dict] = {}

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
        self._assign(rec, update["$set"])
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
        self.docs = {k: r for k, r in self.docs.items() if not self._match(r, flt)}

    def delete_one(self, flt):
        self.docs.pop(flt["_id"], None)

    def create_index(self, key):
        pass


class _Cursor(list):
    def sort(self, key, _direction):
        return sorted(self, key=lambda r: r[key])


class FakeDb(dict):
    def __missing__(self, name):
        self[name] = FakeColl()
        return self[name]


@pytest.fixture
def store():
    return EvalStore(FakeDb(), None, BUCKET)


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


def test_other_run_cannot_save_an_existing_id(store):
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


def test_mongodb_uri_encodes_credentials(monkeypatch):
    for key in ("MONGODB_AUTH_SOURCE", "MONGODB_AUTH_MECHANISM", "MONGODB_HOST", "MONGODB_PORT"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("MONGODB_USER", "us@r")
    monkeypatch.setenv("MONGODB_PASSWORD", "p:/?#w")
    monkeypatch.setenv("MONGODB_DATABASE", "d")
    assert st.mongodb_uri() == "mongodb://us%40r:p%3A%2F%3F%23w@localhost:27017/d"
    monkeypatch.setenv("MONGODB_AUTH_MECHANISM", "SCRAM-SHA-256")
    assert st.mongodb_uri().endswith("/d?authMechanism=SCRAM-SHA-256")
