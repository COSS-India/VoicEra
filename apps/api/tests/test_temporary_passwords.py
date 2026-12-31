"""Temporary passwords end to end through the API: first sign-in, reset, lockout."""

from __future__ import annotations

from collections import defaultdict

import pytest
import redis
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auth import BOT_SERVICE_EMAIL, create_access_token
from app.routers import agents, languages, members, users
from app.services import login_guard, password_service
from scripts import create_org as script
from account_fakes import FakeCollection, FakeRedis

EMAIL = "admin@asha.example"
OWN = "Monsoon#2027"


@pytest.fixture
def db(monkeypatch: pytest.MonkeyPatch):
    store = defaultdict(FakeCollection)
    for module in (
        "app.auth",
        "scripts.create_org",
        "app.services.user_service",
        "app.services.org_service",
        "app.services.member_service",
        "app.services.password_service",
    ):
        monkeypatch.setattr(f"{module}.get_database", lambda: store)
    return store


@pytest.fixture
def tries(monkeypatch: pytest.MonkeyPatch):
    fake = FakeRedis()
    monkeypatch.setattr(login_guard, "_client", fake)
    return fake


@pytest.fixture
def client(db, tries):
    app = FastAPI()
    for module in (users, members, agents, languages):
        app.include_router(module.router, prefix="/api/v1")
    return TestClient(app)


@pytest.fixture
def account(client):
    return script.create_org("Asha Trust", EMAIL, "Asha", None)


def _login(client, password, *, email=EMAIL, ip="49.36.1.1"):
    return client.post(
        "/api/v1/users/login",
        json={"email": email, "password": password},
        headers={"X-Forwarded-For": f"{ip}, 172.18.0.1, 172.18.0.9"},
    )


def _bearer(response):
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _choose(client, headers, password=OWN):
    return client.post("/api/v1/users/set-password", json={"new_password": password}, headers=headers)


def _code(response):
    return response.json()["detail"]["code"]


def test_nothing_works_until_a_new_password_is_set(client, account):
    first = _login(client, account["password"])
    assert first.json()["must_change_password"] is True
    headers = _bearer(first)
    for method, path in (
        ("GET", "/users/me"),
        ("GET", "/users/organisations"),
        ("POST", "/users/switch-organisation"),
        ("GET", "/agents"),
        ("GET", "/members/x"),
        ("GET", "/languages"),
    ):
        blocked = client.request(method, f"/api/v1{path}", headers=headers, json={"org_id": "x"})
        assert (blocked.status_code, _code(blocked)) == (403, "password_change_required"), path

    done = _choose(client, headers)
    assert done.status_code == 200
    assert done.json()["must_change_password"] is False
    assert client.get("/api/v1/users/me", headers=_bearer(done)).status_code == 200


def test_the_temporary_password_and_its_session_stop_working(client, account):
    first = _login(client, account["password"])
    _choose(client, _bearer(first))
    assert _code(_login(client, account["password"])) == "wrong_login"
    assert client.get("/api/v1/users/me", headers=_bearer(first)).status_code == 401
    assert _login(client, OWN).json()["must_change_password"] is False


def test_the_tour_waits_for_the_own_password(client, account):
    # Signing in, leaving, and signing in again must not use up the first sign-in.
    _login(client, account["password"])
    again = _login(client, account["password"])
    assert _choose(client, _bearer(again)).json()["is_first_login"] is True
    assert _login(client, OWN).json()["is_first_login"] is False


@pytest.mark.parametrize(
    ("password", "code"),
    [
        ("Short#1", "weak_password"),
        ("nouppercase#1", "weak_password"),
        ("NoNumber#here", "weak_password"),
        ("NoSymbol123", "weak_password"),
        ("Space only 1", "weak_password"),
        ("Aa1#" + "x" * 69, "weak_password"),
    ],
)
def test_rules_are_enforced_by_the_server(client, account, password, code):
    refused = _choose(client, _bearer(_login(client, account["password"])), password)
    assert (refused.status_code, _code(refused)) == (400, code)
    assert _login(client, account["password"]).status_code == 200


def test_the_temporary_password_cannot_be_kept(client, account, db):
    temp = "Temp-pass-1234"  # one that meets the rules by itself
    db["Users"].docs[0].update(password_service.temporary_fields(temp))
    assert _code(_choose(client, _bearer(_login(client, temp)), temp)) == "same_password"


def test_set_password_is_only_for_temporary_passwords(client, account):
    done = _choose(client, _bearer(_login(client, account["password"])))
    assert _code(_choose(client, _bearer(done), "Another#2027")) == "not_temporary"


def test_reset_signs_out_everywhere_and_keeps_the_data(client, account, db):
    session = _bearer(_choose(client, _bearer(_login(client, account["password"]))))
    db["Agents"].insert_one({"org_id": account["org_id"], "agent_id": "a1"})
    before = {name: list(c.docs) for name, c in db.items() if name != "Users"}
    kept = {k: v for k, v in db["Users"].docs[0].items() if k in ("name", "default_org_id", "created_at")}

    fresh = script.reset_password(EMAIL)
    signed_out = client.get("/api/v1/users/me", headers=session)
    assert (signed_out.status_code, _code(signed_out)) == (401, "password_reset")
    assert _code(_login(client, OWN)) == "wrong_login"

    assert {name: c.docs for name, c in db.items() if name != "Users"} == before
    assert kept.items() <= db["Users"].docs[0].items()
    again = _login(client, fresh["password"])
    assert again.json()["must_change_password"] is True
    assert _choose(client, _bearer(again), "Winter#2027").json()["is_first_login"] is False


def test_a_reset_during_the_change_wins(client, account, db, monkeypatch):
    headers = _bearer(_login(client, account["password"]))
    real = password_service.get_password_hash

    def reset_first(password):
        monkeypatch.setattr(password_service, "get_password_hash", real)
        script.reset_password(EMAIL)
        return real(password)

    monkeypatch.setattr(password_service, "get_password_hash", reset_first)
    assert _code(_choose(client, headers)) == "password_reset"
    assert db["Users"].docs[0]["must_change_password"] is True


def test_temporary_password_expires(client, account, db):
    db["Users"].docs[0]["temp_password_expires_at"] = "2026-01-01T00:00:00+00:00"
    assert _code(_login(client, account["password"])) == "temp_password_expired"
    # Only someone holding the password learns that.
    assert _code(_login(client, "wrong")) == "wrong_login"
    assert _login(client, script.reset_password(EMAIL)["password"]).status_code == 200


def test_unknown_and_wrong_look_the_same(client, account):
    wrong = _login(client, "wrong")
    unknown = _login(client, "wrong", email="nobody@asha.example")
    assert (wrong.status_code, wrong.json()) == (unknown.status_code, unknown.json())


def test_five_wrong_tries_pause_only_whoever_is_guessing(client, account, tries):
    for _ in range(5):
        assert _code(_login(client, "wrong", ip="103.21.5.5")) == "wrong_login"
    paused = _login(client, account["password"], ip="103.21.5.5")
    assert (paused.status_code, _code(paused)) == (429, "too_many_attempts")
    # Made-up addresses in front of the real one don't help.
    spoofed = _login(client, account["password"], ip="8.8.8.8, 103.21.5.5")
    assert spoofed.status_code == 429
    # The organisation itself still gets in.
    assert _login(client, account["password"]).status_code == 200

    tries.skipped = login_guard.WINDOW_SECONDS + 1
    assert _login(client, account["password"], ip="103.21.5.5").status_code == 200


def test_a_reset_lifts_the_pause(client, account):
    for _ in range(6):
        _login(client, "wrong")
    assert _login(client, script.reset_password(EMAIL)["password"]).status_code == 200


def test_signing_in_works_without_redis(client, account, monkeypatch):
    class Down:
        def __getattr__(self, _name):
            raise redis.ConnectionError("down")

    monkeypatch.setattr(login_guard, "_client", Down())
    assert _login(client, account["password"]).status_code == 200
    assert _code(_login(client, "wrong")) == "wrong_login"
    assert script.reset_password(EMAIL)["password"]


def test_older_accounts_and_sessions(client, account, db):
    done = _bearer(_choose(client, _bearer(_login(client, account["password"]))))
    # An account from before: none of the new fields, and a token without a version.
    db["Users"].insert_one({**db["Users"].docs[0], "email": "old@asha.example"})
    old = db["Users"].docs[1]
    for field in ("must_change_password", "password_version"):
        old.pop(field)
    db["Memberships"].insert_one(
        {"email": "old@asha.example", "org_id": account["org_id"], "role": "member"}
    )
    token = create_access_token(
        {"sub": "old@asha.example", "org_id": account["org_id"], "role": "member"}
    )
    headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/v1/users/me", headers=headers).status_code == 200

    assert password_service.require_new_passwords() == 1
    assert _code(client.get("/api/v1/users/me", headers=headers)) == "password_change_required"
    assert client.get("/api/v1/users/me", headers=done).status_code == 200
    assert _choose(client, headers, "Newer#2027").status_code == 200


def test_the_voice_service_token_needs_no_account(client):
    token = create_access_token({"sub": BOT_SERVICE_EMAIL, "org_id": "x", "role": "admin"})
    assert client.get("/api/v1/languages", headers={"Authorization": f"Bearer {token}"}).status_code == 200


def test_a_deleted_account_is_signed_out(client, account, db):
    headers = _bearer(_choose(client, _bearer(_login(client, account["password"]))))
    db["Users"].docs.clear()
    assert client.get("/api/v1/users/me", headers=headers).status_code == 401
