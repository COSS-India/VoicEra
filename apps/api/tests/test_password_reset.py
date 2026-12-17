"""Forgot password and reset by email: hashed single-use links, same replies for
every address, sign-in after saving, and older sessions signed out."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import rbac
from app.auth import get_password_hash
from app.config import get_settings
from app.rbac import BOT_SERVICE_EMAIL
from app.services import login_codes, login_guard, user_service
from app.services.secure import security_audit

KNOWN = "asha@x.gov.in"
OLD_PASSWORD = "Old-Passw0rd!"
NEW_PASSWORD = "N3w-Passw0rd!"


@pytest.fixture
def client(vault_env, secure_db, mail_outbox, monkeypatch):
    get_settings.cache_clear()
    rbac.invalidate_cache()
    monkeypatch.setattr(login_codes, "_indexes_ready", False)
    monkeypatch.setattr(login_codes, "RESEND_WAIT", timedelta(0))
    secure_db["Organizations"].insert_one({"org_id": "org1", "name": "Helpline", "status": "active"})
    secure_db["Users"].insert_one(
        {"email": KNOWN, "password": get_password_hash(OLD_PASSWORD), "default_org_id": "org1", "last_logged_in_at": "2026-01-01"}
    )
    secure_db["Memberships"].insert_one({"email": KNOWN, "org_id": "org1", "role": "admin"})
    import app.main as main_module

    yield TestClient(main_module.app)
    rbac.invalidate_cache()


def _forgot(client, email: str = KNOWN):
    return client.post("/api/v1/users/forgot-password", json={"email": email})


def _token(mail_outbox) -> str:
    return re.search(r"token=([\w-]+)", mail_outbox[-1].text).group(1)


def _reset(client, token: str, password: str = NEW_PASSWORD):
    return client.post("/api/v1/users/reset-password", json={"token": token, "new_password": password})


def test_same_reply_for_every_address_and_only_real_accounts_get_mail(client, mail_outbox):
    known, unknown = _forgot(client), _forgot(client, "nobody@x.gov.in")
    assert known.status_code == unknown.status_code == 200
    assert known.json()["message"].replace(KNOWN, "X") == unknown.json()["message"].replace("nobody@x.gov.in", "X")
    assert [m.to for m in mail_outbox] == [KNOWN] and mail_outbox[0].tag == "password-reset"


def test_links_are_stored_hashed_and_a_new_link_replaces_the_old(client, secure_db, mail_outbox):
    _forgot(client)
    first = _token(mail_outbox)
    user = secure_db["Users"].find_one({"email": KNOWN})
    assert first not in str(user) and user["reset_token_hash"]
    _forgot(client)
    second = _token(mail_outbox)
    assert _reset(client, first).json()["detail"]["code"] == "link_expired"
    assert _reset(client, second).status_code == 200


def test_reset_emails_are_limited(client):
    for _ in range(login_codes.MAX_SENDS_PER_EMAIL):
        assert _forgot(client).status_code == 200
    r = _forgot(client)
    assert r.status_code == 429 and r.json()["detail"]["message"].startswith("Too many reset emails requested")


def test_the_page_can_check_a_link(client, mail_outbox):
    _forgot(client)
    token = _token(mail_outbox)
    ok = client.post("/api/v1/users/reset-password/check", json={"token": token})
    assert ok.status_code == 200 and ok.json()["email"] == KNOWN and ok.json()["expires_at"]
    bad = client.post("/api/v1/users/reset-password/check", json={"token": "nope"})
    assert bad.status_code == 400 and bad.json()["detail"]["code"] == "link_expired"


def test_a_weak_password_doesnt_use_up_the_link(client, mail_outbox):
    _forgot(client)
    token = _token(mail_outbox)
    weak = _reset(client, token, "weak")
    assert weak.status_code == 422 and weak.json()["detail"]["code"] == "weak_password"
    assert _reset(client, token).status_code == 200


def test_the_current_password_is_refused_without_using_up_the_link(client, secure_db, mail_outbox):
    _forgot(client)
    token = _token(mail_outbox)
    same = _reset(client, token, OLD_PASSWORD)
    assert same.status_code == 422
    assert same.json()["detail"] == {"code": "same_password", "message": user_service.SAME_PASSWORD_MESSAGE}
    assert "reset_token_hash" in secure_db["Users"].find_one({"email": KNOWN})
    assert _reset(client, token).status_code == 200


def test_an_account_without_a_password_can_set_one(client, secure_db, mail_outbox):
    secure_db["Users"].update_one({"email": KNOWN}, {"$unset": {"password": ""}})
    _forgot(client)
    assert _reset(client, _token(mail_outbox)).status_code == 200
    assert client.post("/api/v1/users/login", json={"email": KNOWN, "password": NEW_PASSWORD}).status_code == 200


def test_saving_signs_in_clears_the_lockout_and_retires_the_link(client, secure_db, mail_outbox):
    for _ in range(login_guard.MAX_PER_EMAIL):
        login_guard.record_failure(KNOWN, None, reason="test")
    _forgot(client)
    token = _token(mail_outbox)
    r = _reset(client, token)
    assert r.status_code == 200 and r.json()["access_token"] and r.json()["org_id"] == "org1"
    user = secure_db["Users"].find_one({"email": KNOWN})
    assert user["email_verified_at"] and "reset_token_hash" not in user
    assert client.post("/api/v1/users/login", json={"email": KNOWN, "password": NEW_PASSWORD}).status_code == 200
    assert client.post("/api/v1/users/reset-password/check", json={"token": token}).status_code == 400
    assert _reset(client, token).json()["detail"]["message"] == user_service.LINK_EXPIRED_MESSAGE


def test_an_expired_link_fails(client, secure_db, mail_outbox):
    _forgot(client)
    token = _token(mail_outbox)
    secure_db["Users"].update_one(
        {"email": KNOWN}, {"$set": {"reset_token_expires_at": datetime.now(timezone.utc) - timedelta(minutes=1)}}
    )
    assert _reset(client, token).json()["detail"]["code"] == "link_expired"


def test_an_unknown_link_is_refused_before_the_password_is_hashed(client, monkeypatch):
    """bcrypt is slow; an unthrottled route must not run it for any token sent."""

    def no_hashing(_password: str) -> str:
        raise AssertionError("hashed a password for a link that can't work")

    monkeypatch.setattr(user_service, "get_password_hash", no_hashing)
    response = _reset(client, "not-a-real-token")
    assert response.status_code == 400 and response.json()["detail"]["code"] == "link_expired"


def _token_issued(seconds_ago: int, email: str = KNOWN) -> str:
    from jose import jwt

    from app.auth import SECRET_KEY
    from app.config import settings

    now = datetime.now(timezone.utc)
    claims = {"sub": email, "email": email, "org_id": "org1", "role": "admin"}
    return jwt.encode(
        {**claims, "iat": now - timedelta(seconds=seconds_ago), "exp": now + timedelta(hours=1)},
        SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM,
    )


def test_older_sessions_stop_working_after_a_reset(client, mail_outbox):
    old = {"Authorization": f"Bearer {_token_issued(60)}"}
    assert client.get("/api/v1/users/me", headers=old).status_code == 200
    _forgot(client)
    fresh = _reset(client, _token(mail_outbox)).json()["access_token"]
    r = client.get("/api/v1/users/me", headers=old)
    assert r.status_code == 401 and r.json()["detail"] == "Your password was changed. Sign in again."
    assert client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {fresh}"}).status_code == 200
    bot = {"Authorization": f"Bearer {_token_issued(60, BOT_SERVICE_EMAIL)}"}
    assert client.get("/api/v1/users/me", headers=bot).status_code != 401  # service tokens are exempt


def test_older_sessions_count_as_signed_out_on_try_routes(client, mail_outbox):
    """/try routes accept an optional session; one from before a reset is ignored."""
    import asyncio

    from fastapi.security import HTTPAuthorizationCredentials

    from app.routers.try_agent import optional_user

    def who(token: str):
        return asyncio.run(optional_user(HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)))

    old = _token_issued(60)
    assert who(old)["email"] == KNOWN
    _forgot(client)
    fresh = _reset(client, _token(mail_outbox)).json()["access_token"]
    assert who(old) is None
    assert who(fresh)["email"] == KNOWN


def test_the_reset_is_audited_without_the_token(client, secure_db, mail_outbox):
    _forgot(client)
    token = _token(mail_outbox)
    _reset(client, token)
    event = secure_db[security_audit.COLLECTION].find_one({"event_type": "auth.password_reset"})
    assert event and event["outcome"] == "success" and event["category"] == "authentication"
    assert token not in str(event)


def test_old_plaintext_reset_fields_are_removed(client, secure_db):
    secure_db["Users"].update_one(
        {"email": KNOWN}, {"$set": {"reset_token": "plain", "reset_token_expires": "x", "reset_token_used": False}}
    )
    assert user_service.remove_legacy_reset_tokens() == 1
    assert "reset_token" not in secure_db["Users"].find_one({"email": KNOWN})
    assert user_service.remove_legacy_reset_tokens() == 0


def test_auth_options_report_email(client, monkeypatch):
    from app.config import settings

    assert client.get("/api/v1/users/auth-options").json()["email_enabled"] is True
    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "none")
    assert client.get("/api/v1/users/auth-options").json()["email_enabled"] is False
