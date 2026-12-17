"""Sign-up with a confirmed email: sign-up codes, one-time verification tokens,
and sign-up with EMAIL_VERIFICATION_REQUIRED on and off."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import rbac
from app.auth import BOT_SERVICE_EMAIL, get_password_hash, verify_password
from app.config import get_settings, settings
from app.services import login_codes, login_guard

EXISTING = "asha@x.gov.in"
EXISTING_PASSWORD = "Old-Passw0rd!"
NEW = "ravi@x.gov.in"
PASSWORD = "Str0ng-Passw0rd!"


@pytest.fixture
def client(vault_env, secure_db, mail_outbox, monkeypatch):
    get_settings.cache_clear()
    rbac.invalidate_cache()
    monkeypatch.setattr(login_codes, "_indexes_ready", False)
    monkeypatch.setattr(login_codes, "RESEND_WAIT", timedelta(0))
    monkeypatch.setattr(settings, "EMAIL_VERIFICATION_REQUIRED", True)
    secure_db["Organizations"].insert_one({"org_id": "org1", "name": "Helpline", "status": "active"})
    secure_db["Users"].insert_one(
        {"email": EXISTING, "password": get_password_hash(EXISTING_PASSWORD), "default_org_id": "org1"}
    )
    secure_db["Memberships"].insert_one({"email": EXISTING, "org_id": "org1", "role": "super_admin"})
    import app.main as main_module

    yield TestClient(main_module.app)
    rbac.invalidate_cache()


def _send(client, email: str, **kwargs):
    return client.post("/api/v1/users/signup-code", json={"email": email}, **kwargs)


def _code(mail_outbox) -> str:
    return re.search(r"\b(\d{6})\b", mail_outbox[-1].text).group(1)


def _verify(client, email: str, code: str):
    return client.post("/api/v1/users/signup-code/verify", json={"email": email, "code": code})


def _confirmed(client, mail_outbox, email: str) -> dict:
    assert _send(client, email).status_code == 200
    r = _verify(client, email, _code(mail_outbox))
    assert r.status_code == 200, r.text
    return r.json()


def _signup(client, email: str, token: str | None, password: str | None = PASSWORD, org: str = "New Org"):
    body: dict = {"email": email, "organisation_name": org, "name": "Ravi"}
    if password is not None:
        body["password"] = password
    if token is not None:
        body["email_verification_token"] = token
    return client.post("/api/v1/users/signup", json=body)


# --- sign-up codes ----------------------------------------------------------------------------


def test_every_address_gets_a_sign_up_code_with_the_same_reply(client, mail_outbox):
    new, existing = _send(client, NEW), _send(client, EXISTING)
    assert new.status_code == existing.status_code == 200
    assert new.json()["message"].replace(NEW, "X") == existing.json()["message"].replace(EXISTING, "X")
    assert [m.to for m in mail_outbox] == [NEW, EXISTING]
    assert {m.tag for m in mail_outbox} == {"sign-up-code"}


def test_sign_up_code_is_refused_when_the_network_reached_its_organisation_limit(client, mail_outbox, monkeypatch):
    from app.services import sandbox_limits

    monkeypatch.setattr(sandbox_limits, "orgs_from_ip", lambda _ip: 99)
    r = _send(client, NEW, headers={"X-Forwarded-For": "203.0.113.9"})
    assert r.status_code == 429 and r.json()["detail"]["code"] == "org_limit"
    assert mail_outbox == []


def test_a_failed_send_is_reported(client, monkeypatch):
    from app.services import mail

    monkeypatch.setattr(mail, "send", lambda _message: False)
    r = _send(client, NEW)
    assert r.status_code == 502 and r.json()["detail"]["code"] == "email_failed"


def test_sign_up_codes_have_their_own_budget(client, mail_outbox):
    for _ in range(login_codes.MAX_SENDS_PER_EMAIL):
        assert _send(client, NEW).status_code == 200
    over = _send(client, NEW)
    assert over.status_code == 429 and over.json()["detail"]["code"] == "too_many_requests"
    assert client.post("/api/v1/users/login-code", json={"email": NEW}).status_code == 200


def test_sign_in_codes_do_not_confirm_a_sign_up(client, mail_outbox):
    client.post("/api/v1/users/login-code", json={"email": EXISTING})
    sign_in_code = _code(mail_outbox)
    r = _verify(client, EXISTING, sign_in_code)
    assert r.status_code == 400 and r.json()["detail"]["code"] == "code_expired"


# --- verification tokens ----------------------------------------------------------------------


def test_a_right_code_returns_a_token_and_whether_the_account_exists(client, mail_outbox, secure_db):
    new = _confirmed(client, mail_outbox, NEW)
    assert new["account_exists"] is False and new["expires_in"] == 1800
    existing = _confirmed(client, mail_outbox, EXISTING)
    assert existing["account_exists"] is True
    stored = secure_db["LoginCodes"].find_one({"kind": "verification", "email": NEW})
    assert stored["token_hash"] == hashlib.sha256(new["email_verification_token"].encode()).hexdigest()
    assert new["email_verification_token"] not in str(stored)


def test_a_wrong_code_counts_down_and_gets_no_token(client, mail_outbox):
    _send(client, NEW)
    wrong = "000000" if _code(mail_outbox) != "000000" else "111111"
    r = _verify(client, NEW, wrong)
    assert r.status_code == 400 and r.json()["detail"] == {
        "code": "wrong_code",
        "message": "That code isn't right. 4 tries left.",
        "tries_left": 4,
    }


def test_the_token_is_not_a_session(client, mail_outbox):
    token = _confirmed(client, mail_outbox, EXISTING)["email_verification_token"]
    r = client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401


# --- sign-up with verification required -------------------------------------------------------


def test_nobody_can_sign_up_as_the_service_account(client, mail_outbox, secure_db):
    """A person holding the bot's address would get its RBAC bypass and the lent provider keys."""
    assert client.post("/api/v1/users/signup-code", json={"email": BOT_SERVICE_EMAIL}).status_code == 422
    assert _signup(client, BOT_SERVICE_EMAIL, None).status_code == 422
    assert not mail_outbox
    assert secure_db["Users"].count_documents({"email": BOT_SERVICE_EMAIL}) == 0


def test_sign_up_needs_a_token(client):
    r = _signup(client, NEW, None)
    assert r.status_code == 400 and r.json()["detail"]["code"] == "verification_required"


def test_a_valid_token_creates_a_verified_account_once(client, mail_outbox, secure_db):
    token = _confirmed(client, mail_outbox, NEW)["email_verification_token"]
    r = _signup(client, NEW, token)
    assert r.status_code == 201, r.text
    assert r.json()["access_token"] and r.json()["role"] == "super_admin"
    assert secure_db["Users"].find_one({"email": NEW})["email_verified_at"]
    again = _signup(client, NEW, token, org="Second Org")
    assert again.status_code == 400 and again.json()["detail"]["code"] == "verification_expired"


def test_a_token_for_another_email_or_an_expired_one_is_refused(client, mail_outbox, secure_db):
    token = _confirmed(client, mail_outbox, NEW)["email_verification_token"]
    other = _signup(client, "someone@x.gov.in", token)
    assert other.status_code == 400 and other.json()["detail"]["code"] == "verification_expired"
    secure_db["LoginCodes"].update_one(
        {"kind": "verification", "email": NEW},
        {"$set": {"expires_at": datetime.now(timezone.utc) - timedelta(seconds=1)}},
    )
    expired = _signup(client, NEW, token)
    assert expired.status_code == 400 and expired.json()["detail"]["code"] == "verification_expired"
    assert secure_db["Users"].find_one({"email": NEW}) is None


def test_a_weak_password_does_not_use_up_the_token(client, mail_outbox):
    token = _confirmed(client, mail_outbox, NEW)["email_verification_token"]
    weak = _signup(client, NEW, token, password="weak")
    assert weak.status_code == 422 and weak.json()["detail"]["code"] == "weak_password"
    assert _signup(client, NEW, token).status_code == 201


def test_a_verified_account_adds_an_organisation_without_its_password(client, mail_outbox, secure_db):
    """A3: the confirmed email is the proof; a verified account's password stays as it was."""
    secure_db["Users"].update_one({"email": EXISTING}, {"$set": {"email_verified_at": "2026-12-01"}})
    token = _confirmed(client, mail_outbox, EXISTING)["email_verification_token"]
    r = _signup(client, EXISTING, token, password=None, org="Second Helpline")
    assert r.status_code == 201, r.text
    assert {"org1", r.json()["org_id"]} <= {o["org_id"] for o in r.json()["organisations"]}
    assert secure_db["Memberships"].count_documents({"email": EXISTING}) == 2
    assert verify_password(EXISTING_PASSWORD, secure_db["Users"].find_one({"email": EXISTING})["password"])


def test_an_unverified_account_keeps_its_password_and_becomes_verified(client, mail_outbox, secure_db):
    """An account made before verification adds an organisation with a code; its
    password keeps working and the address now counts as verified."""
    token = _confirmed(client, mail_outbox, EXISTING)["email_verification_token"]
    r = _signup(client, EXISTING, token, password=None, org="Owner's Org")
    assert r.status_code == 201, r.text
    user = secure_db["Users"].find_one({"email": EXISTING})
    assert user["email_verified_at"] and verify_password(EXISTING_PASSWORD, user["password"])
    login = client.post("/api/v1/users/login", json={"email": EXISTING, "password": EXISTING_PASSWORD})
    assert login.status_code == 200


def test_auth_options_report_the_verification_setting(client, monkeypatch):
    assert client.get("/api/v1/users/auth-options").json() == {
        "email_enabled": True,
        "email_verification_required": True,
    }
    monkeypatch.setattr(settings, "EMAIL_VERIFICATION_REQUIRED", False)
    assert client.get("/api/v1/users/auth-options").json()["email_verification_required"] is False


# --- sign-up without verification -------------------------------------------------------------


@pytest.fixture
def unverified(client, monkeypatch):
    monkeypatch.setattr(settings, "EMAIL_VERIFICATION_REQUIRED", False)
    return client


def test_without_verification_sign_up_works_as_before(unverified, secure_db):
    r = _signup(unverified, NEW, None)
    assert r.status_code == 201, r.text
    assert "email_verified_at" not in secure_db["Users"].find_one({"email": NEW})


def test_without_verification_an_existing_account_needs_its_password(unverified, secure_db):
    assert _signup(unverified, EXISTING, None, password=None).status_code == 400
    assert _signup(unverified, EXISTING, None, password="Wrong-Passw0rd!").status_code == 400
    assert _signup(unverified, EXISTING, None, password=EXISTING_PASSWORD).status_code == 201
    assert "email_verified_at" not in secure_db["Users"].find_one({"email": EXISTING})


def test_without_verification_wrong_passwords_hit_the_lockout(unverified):
    for n in range(login_guard.MAX_PER_EMAIL):
        assert _signup(unverified, EXISTING, None, password=f"Wrong-guess-{n}!").status_code == 400
    assert _signup(unverified, EXISTING, None, password=EXISTING_PASSWORD).status_code == 429


def test_racing_sign_ups_for_one_new_address_get_account_exists(unverified, secure_db, monkeypatch):
    from app.services import user_service

    secure_db["Users"].create_index("email", name="email_unique", unique=True)  # as database_init does
    monkeypatch.setattr(user_service, "find_user", lambda _email: None)  # both requests saw no account
    assert _signup(unverified, NEW, None).status_code == 201
    r = _signup(unverified, NEW, None, org="Racing Org")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "account_exists"
    assert secure_db["Organizations"].find_one({"name": "Racing Org"}) is None
