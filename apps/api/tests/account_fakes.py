"""In-memory stand-ins for the few MongoDB and Redis calls sign-in uses."""

from __future__ import annotations

import re
import time
from fnmatch import fnmatch
from types import SimpleNamespace


class _Cursor(list):
    def sort(self, key, _direction=1):  # type: ignore[override]
        return _Cursor(sorted(self, key=lambda doc: str(doc.get(key))))


class FakeCollection:
    def __init__(self) -> None:
        self.docs: list[dict] = []

    @staticmethod
    def _matches(doc: dict, query: dict) -> bool:
        for key, want in query.items():
            have = doc.get(key)
            if isinstance(want, dict) and "$regex" in want:
                if not re.search(want["$regex"], str(have), re.IGNORECASE):
                    return False
            elif isinstance(want, dict) and "$in" in want:
                if have not in want["$in"]:
                    return False
            elif isinstance(want, dict) and "$exists" in want:
                if (key in doc) != want["$exists"]:
                    return False
            elif have != want:
                return False
        return True

    def find(self, query: dict | None = None, *_args) -> _Cursor:
        return _Cursor(dict(d) for d in self.docs if self._matches(d, query or {}))

    def find_one(self, query: dict, *_args) -> dict | None:
        return next(iter(self.find(query)), None)

    def insert_one(self, doc: dict) -> None:
        self.docs.append(dict(doc))

    def update_many(self, query: dict, change: dict) -> SimpleNamespace:
        return self._update([d for d in self.docs if self._matches(d, query)], change)

    def update_one(self, query: dict, change: dict) -> SimpleNamespace:
        return self._update([d for d in self.docs if self._matches(d, query)][:1], change)

    @staticmethod
    def _update(docs: list[dict], change: dict) -> SimpleNamespace:
        assert set(change) <= {"$set", "$unset", "$inc"}
        for doc in docs:
            doc.update(change.get("$set", {}))
            for key in change.get("$unset", {}):
                doc.pop(key, None)
            for key, by in change.get("$inc", {}).items():
                doc[key] = doc.get(key, 0) + by
        return SimpleNamespace(matched_count=len(docs), modified_count=len(docs))


class FakeRedis:
    """Strings with expiry; ``now`` can be moved forward by a test."""

    def __init__(self) -> None:
        self.data: dict[str, tuple[int, float]] = {}
        self.skipped = 0.0

    def _now(self) -> float:
        return time.monotonic() + self.skipped

    def _live(self, key: str) -> tuple[int, float] | None:
        item = self.data.get(key)
        return item if item and item[1] > self._now() else None

    def set(self, key, value, *, ex, nx):
        if not (nx and self._live(key)):
            self.data[key] = (int(value), self._now() + ex)

    def incr(self, key):
        value, ends = self._live(key) or (0, float("inf"))
        self.data[key] = (value + 1, ends)
        return value + 1

    def get(self, key):
        item = self._live(key)
        return str(item[0]) if item else None

    def expire(self, key, seconds):
        if item := self._live(key):
            self.data[key] = (item[0], self._now() + seconds)

    def delete(self, *keys):
        for key in keys:
            self.data.pop(key, None)

    def scan_iter(self, pattern):
        return [key for key in self.data if fnmatch(key, pattern)]

    def pipeline(self):
        return _Pipeline(self)


class _Pipeline:
    def __init__(self, client: FakeRedis) -> None:
        self._client, self._calls = client, []

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return None

    def __getattr__(self, name):
        return lambda *args, **kwargs: self._calls.append((name, args, kwargs))

    def execute(self):
        return [getattr(self._client, n)(*a, **k) for n, a, k in self._calls]
