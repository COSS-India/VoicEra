"""Campaign repository unit tests."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from unittest.mock import MagicMock

import pytest
from app.constants.campaign import QUEUED_RUN_WRITE_CHUNK_SIZE
from app.services.campaign import campaign_repository as repo


@pytest.fixture(autouse=True)
def _clear_stores(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    campaigns: dict[str, dict[str, Any]] = {}
    queued: dict[str, dict[str, Any]] = {}

    class FakeCampaigns:
        def insert_one(self, doc: dict[str, Any]) -> None:
            campaigns[doc["campaign_id"]] = dict(doc)

        def find_one(self, query: dict[str, Any]) -> dict[str, Any] | None:
            if "campaign_id" in query:
                doc = campaigns.get(query["campaign_id"])
                if not doc:
                    return None
                if "org_id" in query and doc.get("org_id") != query["org_id"]:
                    return None
                return dict(doc)
            return None

        def update_one(self, query: dict[str, Any], update: dict[str, Any]) -> MagicMock:
            doc = self.find_one(query)
            result = MagicMock()
            if not doc:
                result.matched_count = 0
                return result
            if "$set" in update:
                campaigns[doc["campaign_id"]].update(update["$set"])
            if "$push" in update:
                campaigns[doc["campaign_id"]].setdefault("logs", []).append(
                    update["$push"]["logs"]
                )
            result.matched_count = 1
            return result

        def delete_one(self, query: dict[str, Any]) -> MagicMock:
            cid = query.get("campaign_id")
            result = MagicMock()
            if cid and cid in campaigns:
                del campaigns[cid]
                result.deleted_count = 1
            else:
                result.deleted_count = 0
            return result

        def count_documents(self, query: dict[str, Any]) -> int:
            source_id = query.get("source_id")
            if source_id is None:
                return len(campaigns)
            return sum(1 for d in campaigns.values() if d.get("source_id") == source_id)

        def find(self, query: dict[str, Any]) -> list[dict[str, Any]]:
            return [dict(v) for v in campaigns.values() if v.get("org_id") == query.get("org_id")]

    class FakeCursor:
        def __init__(self, docs: list[dict[str, Any]]) -> None:
            self._docs = docs

        def sort(self, spec):
            for key, direction in reversed(spec):
                self._docs.sort(
                    key=lambda doc: (doc.get(key) is None, doc.get(key) or ""),
                    reverse=direction < 0,
                )
            return self

        def limit(self, count: int):
            self._docs = self._docs[:count]
            return self

        def __iter__(self):
            return iter(self._docs)

    class FakeQueued:
        def __init__(self) -> None:
            self.docs: dict[str, dict[str, Any]] = queued
            self.insert_batches: list[int] = []

        def insert_many(self, docs: list[dict[str, Any]]) -> None:
            self.insert_batches.append(len(docs))
            for doc in docs:
                self.docs[doc["queued_run_id"]] = dict(doc)

        def _matches(self, doc: dict[str, Any], query: dict[str, Any]) -> bool:
            if "campaign_id" in query and doc.get("campaign_id") != query["campaign_id"]:
                return False
            if "state" in query and doc.get("state") != query["state"]:
                return False
            if "claim_id" in query and doc.get("claim_id") != query["claim_id"]:
                return False
            if "call_id" in query and doc.get("call_id") != query["call_id"]:
                return False
            queued_ids = query.get("queued_run_id")
            if isinstance(queued_ids, dict) and "$in" in queued_ids:
                if doc.get("queued_run_id") not in queued_ids["$in"]:
                    return False
            if "$or" in query:
                scheduled = doc.get("scheduled_for")
                before = query["$or"][1]["scheduled_for"]["$lte"]
                if scheduled is not None and scheduled > before:
                    return False
            return True

        def find(self, query, projection=None):
            matched = [dict(doc) for doc in self.docs.values() if self._matches(doc, query)]
            return FakeCursor(matched)

        def update_many(self, query, update):
            count = 0
            for doc in self.docs.values():
                if self._matches(doc, query):
                    doc.update(update["$set"])
                    count += 1
            result = MagicMock()
            result.modified_count = count
            return result

        def count_documents(self, query: dict[str, Any]) -> int:
            total = 0
            for doc in self.docs.values():
                if doc.get("campaign_id") != query.get("campaign_id"):
                    continue
                if "state" in query and doc.get("state") != query["state"]:
                    continue
                total += 1
            return total

        def delete_many(self, query: dict[str, Any]) -> MagicMock:
            cid = query.get("campaign_id")
            remove = [
                qid
                for qid, doc in self.docs.items()
                if doc.get("campaign_id") == cid
            ]
            for qid in remove:
                del self.docs[qid]
            result = MagicMock()
            result.deleted_count = len(remove)
            return result

    fake_db = {
        "Campaigns": FakeCampaigns(),
        "QueuedRuns": FakeQueued(),
        "Organizations": MagicMock(),
    }

    def get_database():
        return fake_db

    monkeypatch.setattr(repo, "get_database", get_database)
    monkeypatch.setattr(
        "app.services.campaign.campaign_repository.get_database", get_database
    )
    campaigns.clear()
    queued.clear()
    return fake_db


def test_create_and_get_campaign() -> None:
    doc = repo.create_campaign(
        {
            "org_id": "org-1",
            "name": "Test",
            "agent_id": "agent-1",
            "source_id": "campaigns/org-1/file.csv",
        }
    )
    fetched = repo.get_campaign_by_id(doc["campaign_id"])
    assert fetched is not None
    assert fetched["state"] == "created"


def test_bulk_create_and_claim_queued_runs() -> None:
    campaign = repo.create_campaign(
        {
            "org_id": "org-1",
            "name": "Dial",
            "agent_id": "agent-1",
            "source_id": "campaigns/org-1/file.csv",
        }
    )
    cid = campaign["campaign_id"]
    repo.bulk_create_queued_runs(
        [
            {
                "campaign_id": cid,
                "source_uuid": "row_1",
                "context_variables": {"phone_number": "+14155550001"},
            },
            {
                "campaign_id": cid,
                "source_uuid": "row_2",
                "context_variables": {"phone_number": "+14155550002"},
            },
        ]
    )
    claimed = repo.claim_queued_runs_for_processing(
        cid,
        scheduled_before=datetime.now(timezone.utc),
        limit=1,
    )
    assert len(claimed) == 1
    assert claimed[0]["state"] == "processing"


def test_bulk_create_chunks_inserts_under_documentdb_cap(_clear_stores) -> None:
    campaign = repo.create_campaign(
        {
            "org_id": "org-1",
            "name": "Chunked",
            "agent_id": "agent-1",
            "source_id": "campaigns/org-1/file.csv",
        }
    )
    cid = campaign["campaign_id"]
    total = QUEUED_RUN_WRITE_CHUNK_SIZE + 25
    repo.bulk_create_queued_runs(
        [
            {
                "campaign_id": cid,
                "source_uuid": f"row_{idx}",
                "context_variables": {"phone_number": f"+1415555{idx:04d}"},
            }
            for idx in range(total)
        ]
    )
    batches = _clear_stores["QueuedRuns"].insert_batches
    assert batches == [QUEUED_RUN_WRITE_CHUNK_SIZE, 25]
    assert all(size <= 25000 for size in batches)


def test_claim_queued_runs_honours_limit_in_one_pass() -> None:
    campaign = repo.create_campaign(
        {
            "org_id": "org-1",
            "name": "Claim",
            "agent_id": "agent-1",
            "source_id": "campaigns/org-1/file.csv",
        }
    )
    cid = campaign["campaign_id"]
    repo.bulk_create_queued_runs(
        [
            {
                "campaign_id": cid,
                "source_uuid": f"row_{idx}",
                "context_variables": {"phone_number": f"+1415555{idx:04d}"},
            }
            for idx in range(5)
        ]
    )
    claimed = repo.claim_queued_runs_for_processing(
        cid,
        scheduled_before=datetime.now(timezone.utc),
        limit=3,
    )
    assert len(claimed) == 3
    assert all(row["state"] == "processing" for row in claimed)
    leftover = repo.claim_queued_runs_for_processing(
        cid,
        scheduled_before=datetime.now(timezone.utc),
        limit=10,
    )
    assert len(leftover) == 2
