"""Shared provider keys: every organisation can use them, no user can read them."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auth import BOT_SERVICE_EMAIL, get_current_user
from app.config import settings
from app.models.schemas import MemberInvite
from app.routers import auth
from app.services import auth_service, member_service

PLATFORM = "platform01"
NEW = "neworg01"
SHARED = {"stt_api_key": "platform-stt-secret", "tts_api_key": "platform-tts-secret"}
OWN = {"stt_api_key": "own-stt-secret", "tts_api_key": "own-tts-secret"}


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch):
    """In-memory ProviderAuth: {(org, provider): auth}."""
    data = {(PLATFORM, "bodhan"): SHARED, (PLATFORM, "plivo"): {"auth_id": "x"}}

    def get(org_id, provider, *, mask_secrets=False):
        found = data.get((org_id, provider))
        return found and {"org_id": org_id, "provider": provider, "auth": dict(found)}

    monkeypatch.setattr(auth_service, "get_provider_auth", get)
    monkeypatch.setattr(
        auth_service,
        "list_configured_providers",
        lambda org: sorted(p for o, p in data if o == org),
    )
    monkeypatch.setattr(settings, "DEFAULT_PROVIDERS_ORG_ID", PLATFORM)
    monkeypatch.setattr(settings, "DEFAULT_PROVIDERS", "bodhan, openai, plivo")
    return data


def _client(email: str, role: str = "admin") -> TestClient:
    app = FastAPI()
    app.include_router(auth.router, prefix="/api/v1")
    app.dependency_overrides[get_current_user] = lambda: {
        "email": email,
        "org_id": NEW,
        "role": role,
    }
    return TestClient(app)


def test_only_stored_non_telephony_providers_are_shared(store):
    # openai is listed but has no key; plivo has one but is telephony.
    assert auth_service.shared_providers() == {"bodhan"}
    assert auth_service.available_providers(NEW) == ["bodhan"]
    assert auth_service.resolve_provider_auth(NEW, "plivo") is None


def test_off_by_default(store, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "DEFAULT_PROVIDERS_ORG_ID", "")
    assert auth_service.available_providers(NEW) == []
    assert auth_service.resolve_provider_auth(NEW, "bodhan") is None


def test_own_key_wins(store):
    store[(NEW, "bodhan")] = OWN
    assert auth_service.resolve_provider_auth(NEW, "bodhan")["auth"] == OWN


@pytest.mark.parametrize("role", ["super_admin", "admin", "member"])
def test_users_never_get_the_shared_key(store, role):
    client = _client("owner@neworg.example", role)
    response = client.get("/api/v1/auth/bodhan")
    assert response.status_code == 404
    assert "secret" not in response.text
    assert client.get("/api/v1/auth/configured").json() == []


def test_voice_runtime_gets_the_shared_key(store):
    response = _client(BOT_SERVICE_EMAIL).get("/api/v1/auth/bodhan")
    assert response.status_code == 200
    assert response.json()["auth"] == SHARED
    assert response.json()["org_id"] == NEW


@pytest.mark.parametrize("email", [BOT_SERVICE_EMAIL, "Bot@Voicera.Internal"])
def test_nobody_can_register_the_service_email(email):
    invite = MemberInvite.model_construct(email=email, password="long-enough-pass")
    with (
        patch("app.services.member_service.get_database") as db,
        patch("app.services.member_service.org_service.get_organisation", return_value={}),
    ):
        invited = member_service.invite_member(invite, "a@b.example", NEW, "admin")
        joined = member_service.join_organisation(email, "long-enough-pass", NEW)
    assert invited["message"] == joined["message"] == "This email address can't be used"
    db.assert_not_called()
