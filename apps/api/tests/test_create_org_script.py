"""scripts/create_org.py: operator-created organisations and password resets."""

from __future__ import annotations

import re
from collections import defaultdict

import pytest

from app.auth import BOT_SERVICE_EMAIL, verify_password
from app.services import user_service
from scripts import create_org as script


class _Cursor(list):
    def sort(self, key, _direction=1):  # type: ignore[override]
        return _Cursor(sorted(self, key=lambda doc: str(doc.get(key))))


class _Collection:
    """The few collection calls the script and sign-up use."""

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
            elif have != want:
                return False
        return True

    def find(self, query: dict | None = None, *_args) -> _Cursor:
        return _Cursor(dict(d) for d in self.docs if self._matches(d, query or {}))

    def find_one(self, query: dict) -> dict | None:
        return next(iter(self.find(query)), None)

    def insert_one(self, doc: dict) -> None:
        self.docs.append(dict(doc))

    def update_one(self, query: dict, change: dict) -> None:
        for doc in self.docs:
            if self._matches(doc, query):
                doc.update(change["$set"])
                return


@pytest.fixture
def db(monkeypatch: pytest.MonkeyPatch):
    store = defaultdict(_Collection)
    for module in (
        "scripts.create_org",
        "app.services.user_service",
        "app.services.org_service",
        "app.services.member_service",
    ):
        monkeypatch.setattr(f"{module}.get_database", lambda: store)
    return store


def test_new_admin_can_log_in_and_gets_the_first_login_tour(db):
    made = script.create_org(" Asha Trust ", "admin@asha.example", "Asha", 25)
    org = db["Organizations"].find_one({"org_id": made["org_id"]})
    assert (org["name"], org["concurrent_call_limit"]) == ("Asha Trust", 25)
    stored = db["Users"].find_one({"email": made["email"]})
    assert made["password"] not in str(stored)

    login = user_service.validate_user_and_get_token(made["email"], made["password"])
    assert login["status"] == "success"
    assert (login["org_id"], login["role"]) == (made["org_id"], "super_admin")
    assert login["is_first_login"] is True


def test_default_limit_is_left_to_the_server(db):
    made = script.create_org("Asha Trust", "admin@asha.example", "", None)
    assert "concurrent_call_limit" not in db["Organizations"].find_one({"org_id": made["org_id"]})


@pytest.mark.parametrize(
    ("org", "email", "limit"),
    [
        ("asha trust", "new@asha.example", None),
        ("Other", "Admin@Asha.example", None),
        ("Other", "not-an-email", None),
        ("  ", "new@asha.example", None),
        ("Other", "new@asha.example", 0),
        ("Other", BOT_SERVICE_EMAIL, None),
    ],
)
def test_refuses_and_changes_nothing(db, org, email, limit):
    script.create_org("Asha Trust", "admin@asha.example", "Asha", None)
    before = {name: list(c.docs) for name, c in db.items()}
    with pytest.raises(script.ScriptError):
        script.create_org(org, email, "X", limit)
    assert {name: c.docs for name, c in db.items() if c.docs} == {
        name: docs for name, docs in before.items() if docs
    }


def test_reset_password(db):
    made = script.create_org("Asha Trust", "admin@asha.example", "Asha", None)
    fresh = script.reset_password("ADMIN@asha.example")
    stored = db["Users"].find_one({"email": made["email"]})["password"]
    assert verify_password(fresh["password"], stored)
    assert not verify_password(made["password"], stored)
    with pytest.raises(script.ScriptError):
        script.reset_password("nobody@asha.example")
