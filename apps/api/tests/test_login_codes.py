"""Sign in with an emailed one-time code. A code never creates an account."""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import rbac
from app.config import get_settings, settings
from app.services import login_codes, login_guard

KNOWN = "old@x.gov.in"
UNKNOWN = "nobody@x.gov.in"


@pytest.fixture
def client(vault_env, secure_db, mail_outbox, monkeypatch: pytest.MonkeyPatch):
    get_settings.cache_clear()
    rbac.invalidate_cache()
    monkeypatch.setattr(login_codes, "_indexes_ready", False)
    monkeypatch.setattr(login_codes, "RESEND_WAIT", timedelta(0))  # one test turns it back on
    secure_db["Organizations"].insert_one({"org_id": "ex01", "name": "Existing", "status": "active"})
    secure_db["Users"].insert_one({"email": KNOWN, "default_org_id": "ex01", "last_logged_in_at": "2026-01-01"})
    secure_db["Memberships"].insert_one({"email": KNOWN, "org_id": "ex01", "role": "admin"})
    import app.main as main_module

    yield TestClient(main_module.app)
    rbac.invalidate_cache()


def _request(client, email: str, **headers):
    return client.post("/api/v1/users/login-code", json={"email": email}, headers=headers)


def _verify(client, email: str, code: str):
    return client.post("/api/v1/users/login-code/verify", json={"email": email, "code": code})


def _last_code(mail_outbox) -> str:
    return mail_outbox[-1].subject.split()[0]


def _wrong(code: str) -> str:
    return "000000" if code != "000000" else "111111"


def test_existing_user_signs_in_with_a_code(client, secure_db, mail_outbox):
    r = _request(client, "Old@X.gov.in")
    assert r.status_code == 200 and r.json()["expires_in"] == 600 and "resend_after" in r.json()
    assert mail_outbox[-1].to == KNOWN and mail_outbox[-1].tag == "sign-in-code"
    body = _verify(client, KNOWN, _last_code(mail_outbox)).json()
    assert body["org_id"] == "ex01" and body["role"] == "admin" and body["is_first_login"] is False
    assert secure_db["Users"].find_one({"email": KNOWN})["email_verified_at"]


def _password_login(client, email: str, password: str):
    return client.post("/api/v1/users/login", json={"email": email, "password": password})


def test_first_code_sign_in_removes_a_password_set_without_proof(client, secure_db, mail_outbox):
    """Pre-hijack: whoever created an unverified account may not own the address,
    so the first proof by code removes their password and ends their sessions."""
    from app.auth import create_access_token, get_password_hash

    secure_db["Users"].update_one({"email": KNOWN}, {"$set": {"password": get_password_hash("Squatt3r-pass!")}})
    squatter = {"Authorization": f"Bearer {create_access_token({'sub': KNOWN, 'org_id': 'ex01', 'role': 'admin'})}"}
    assert client.get("/api/v1/users/me", headers=squatter).status_code == 200
    import time

    time.sleep(1.1)  # token times are whole seconds
    _request(client, KNOWN)
    owner = _verify(client, KNOWN, _last_code(mail_outbox)).json()["access_token"]
    assert "password" not in secure_db["Users"].find_one({"email": KNOWN})
    assert _password_login(client, KNOWN, "Squatt3r-pass!").status_code == 401
    assert client.get("/api/v1/users/me", headers=squatter).status_code == 401
    assert client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {owner}"}).status_code == 200


def test_a_verified_account_keeps_its_password_on_code_sign_in(client, secure_db, mail_outbox):
    from app.auth import get_password_hash

    secure_db["Users"].update_one(
        {"email": KNOWN}, {"$set": {"password": get_password_hash("Own3r-pass!"), "email_verified_at": "2026-12-01"}}
    )
    _request(client, KNOWN)
    assert _verify(client, KNOWN, _last_code(mail_outbox)).status_code == 200
    assert _password_login(client, KNOWN, "Own3r-pass!").status_code == 200


def test_a_code_never_creates_an_account(client, secure_db, mail_outbox):
    assert _request(client, UNKNOWN).status_code == 200
    assert mail_outbox == []  # nothing is sent to an address with no account
    assert secure_db["LoginCodes"].find_one({"kind": "code", "email": UNKNOWN})  # but a code exists
    assert _verify(client, UNKNOWN, "123456").status_code == 400
    assert secure_db["Users"].count_documents({"email": UNKNOWN}) == 0
    assert secure_db["Organizations"].count_documents({}) == 1


def test_known_and_unknown_addresses_get_the_same_replies(client, mail_outbox):
    known, unknown = _request(client, KNOWN), _request(client, UNKNOWN)
    assert known.status_code == unknown.status_code == 200
    assert known.json()["message"].replace(KNOWN, "X") == unknown.json()["message"].replace(UNKNOWN, "X")
    wrong_known = _verify(client, KNOWN, _wrong(_last_code(mail_outbox)))
    wrong_unknown = _verify(client, UNKNOWN, "000000")
    assert wrong_known.status_code == wrong_unknown.status_code == 400
    assert wrong_known.json() == wrong_unknown.json()
    assert wrong_known.json()["detail"] == {"code": "wrong_code", "message": "That code isn't right. 4 tries left.", "tries_left": 4}


def test_codes_work_once(client, mail_outbox):
    _request(client, KNOWN)
    code = _last_code(mail_outbox)
    assert _verify(client, KNOWN, code).status_code == 200
    again = _verify(client, KNOWN, code)
    assert again.status_code == 400 and again.json()["detail"]["code"] == "code_expired"


def test_wrong_codes_count_down_then_the_code_stops_working(client, mail_outbox):
    _request(client, KNOWN)
    code = _last_code(mail_outbox)
    left = [_verify(client, KNOWN, _wrong(code)).json()["detail"].get("tries_left") for _ in range(4)]
    assert left == [4, 3, 2, 1]
    fifth = _verify(client, KNOWN, _wrong(code)).json()["detail"]
    assert fifth == {"code": "code_expired", "message": "That code has stopped working. Send a new one."}
    # Five failures also lock the address, so even the right code is refused.
    assert _verify(client, KNOWN, code).status_code in (400, 429)


def test_one_try_left_is_singular(client, mail_outbox):
    _request(client, KNOWN)
    code = _last_code(mail_outbox)
    for _ in range(3):
        _verify(client, KNOWN, _wrong(code))
    assert _verify(client, KNOWN, _wrong(code)).json()["detail"]["message"] == "That code isn't right. 1 try left."


def test_a_new_code_replaces_the_old_one(client, mail_outbox):
    _request(client, KNOWN)
    first = _last_code(mail_outbox)
    _request(client, KNOWN)
    second = _last_code(mail_outbox)
    if first != second:
        assert _verify(client, KNOWN, first).status_code == 400
    assert _verify(client, KNOWN, second).status_code == 200


def test_a_sign_up_code_doesnt_sign_in(client, secure_db):
    code = login_codes.issue_code(KNOWN, "signup", None)
    assert _verify(client, KNOWN, code).json()["detail"]["code"] == "code_expired"


def test_codes_with_spaces_are_accepted_and_bad_input_is_422(client, mail_outbox):
    _request(client, KNOWN)
    code = _last_code(mail_outbox)
    assert _verify(client, KNOWN, f"{code[:3]} {code[3:]}").status_code == 200
    assert _verify(client, KNOWN, "12ab56").status_code == 422
    assert _request(client, "not-an-email").status_code == 422


def test_sends_per_address_are_limited(client):
    for _ in range(login_codes.MAX_SENDS_PER_EMAIL):
        assert _request(client, KNOWN).status_code == 200
    r = _request(client, KNOWN)
    assert r.status_code == 429 and r.json()["detail"]["code"] == "too_many_requests"
    assert r.json()["detail"]["message"].startswith("Too many codes requested. Try again in")
    assert int(r.headers["Retry-After"]) > 0


def test_sends_per_network_are_limited(client):
    network = {"X-Forwarded-For": "203.0.113.9"}
    for n in range(login_codes.MAX_SENDS_PER_IP):
        assert _request(client, f"p{n}@x.gov.in", **network).status_code == 200
    assert _request(client, "one-more@x.gov.in", **network).status_code == 429
    assert _request(client, "one-more@x.gov.in", **{"X-Forwarded-For": "198.51.100.1"}).status_code == 200


def test_reset_emails_have_their_own_budget(client):
    for _ in range(login_codes.MAX_SENDS_PER_EMAIL):
        _request(client, KNOWN)
    assert _request(client, KNOWN).status_code == 429
    assert client.post("/api/v1/users/forgot-password", json={"email": KNOWN}).status_code == 200


def test_resending_needs_a_short_wait(client, monkeypatch):
    monkeypatch.setattr(login_codes, "RESEND_WAIT", timedelta(seconds=30))
    assert _request(client, KNOWN).status_code == 200
    r = _request(client, KNOWN)
    assert r.status_code == 429 and r.json()["detail"]["code"] == "resend_too_soon"
    assert 0 < int(r.headers["Retry-After"]) <= 30
    assert _request(client, KNOWN).json()["detail"]["message"].startswith("Wait ")


def test_a_locked_address_gets_no_new_code(client, mail_outbox):
    for _ in range(login_guard.MAX_PER_EMAIL):
        login_guard.record_failure(KNOWN, None, reason="test")
    r = _request(client, KNOWN)
    assert r.status_code == 429 and r.json()["detail"]["code"] == "locked" and mail_outbox == []


def test_refuses_when_email_is_not_set_up(client, monkeypatch):
    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "none")
    r = _request(client, KNOWN)
    assert r.status_code == 503 and r.json()["detail"]["code"] == "email_unavailable"


def test_only_hashes_are_stored(client, secure_db, mail_outbox):
    _request(client, KNOWN)
    code = _last_code(mail_outbox)
    stored = secure_db["LoginCodes"].find_one({"kind": "code", "email": KNOWN})
    assert code not in str(stored)
