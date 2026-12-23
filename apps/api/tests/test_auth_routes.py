"""Provider-level auth catalog and credential persistence routes."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auth import get_current_user
from app.routers import auth

_STORE: dict[tuple[str, str], dict[str, Any]] = {}


def _admin_user() -> dict[str, Any]:
    return {
        "email": "admin@example.com",
        "org_id": "org-1",
        "role": "admin",
    }


def _member_user() -> dict[str, Any]:
    return {
        "email": "member@example.com",
        "org_id": "org-1",
        "role": "member",
    }


def _bot_user() -> dict[str, Any]:
    return {
        "email": "bot@voicera.internal",
        "org_id": "org-1",
        "role": "admin",
    }


def _upsert(org_id: str, provider: str, auth_body: dict[str, Any]) -> dict[str, Any]:
    from app.services.provider_auth_catalog import validate_auth_payload

    validated = validate_auth_payload(provider, auth_body)
    key = (org_id, provider)
    existing = _STORE.get(key)
    now = "2026-01-01T00:00:00+00:00"
    if existing:
        doc = {
            **existing,
            "auth": validated,
            "updated_at": now,
        }
    else:
        doc = {
            "org_id": org_id,
            "provider": provider,
            "auth": validated,
            "created_at": now,
            "updated_at": now,
        }
    _STORE[key] = doc
    return {
        "org_id": org_id,
        "provider": provider,
        "auth": validated,
        "created_at": doc["created_at"],
        "updated_at": doc["updated_at"],
    }


def _get(org_id: str, provider: str, *, mask_secrets: bool = False) -> dict[str, Any] | None:
    from app.services.auth_service import mask_auth_secrets

    doc = _STORE.get((org_id, provider))
    if not doc:
        return None
    auth_body = dict(doc["auth"])
    if mask_secrets:
        auth_body = mask_auth_secrets(provider, auth_body)
    return {
        "org_id": doc["org_id"],
        "provider": doc["provider"],
        "auth": auth_body,
        "created_at": doc["created_at"],
        "updated_at": doc["updated_at"],
    }


def _configured(org_id: str) -> list[str]:
    return sorted(p for (o, p) in _STORE if o == org_id)


def _delete(org_id: str, provider: str) -> bool:
    return _STORE.pop((org_id, provider), None) is not None


def _make_client(user_factory) -> TestClient:
    app = FastAPI()
    app.include_router(auth.router, prefix="/api/v1")
    app.dependency_overrides[get_current_user] = user_factory
    return TestClient(app)


def setup_function() -> None:
    _STORE.clear()


def test_auth_catalog_flat_by_provider():
    client = _make_client(_admin_user)
    response = client.get("/api/v1/auth/catalog")
    assert response.status_code == 200
    body = response.json()
    assert "openai" in body
    assert "vobiz" in body
    assert "stt" not in body  # flat by provider, not nested by kind
    openai = body["openai"]
    assert set(openai["kinds"]) == {"stt", "tts", "llm"}
    assert "api_key" in openai["fields"]


def test_auth_catalog_google_merges_field_families():
    client = _make_client(_admin_user)
    response = client.get("/api/v1/auth/catalog/google")
    assert response.status_code == 200
    fields = response.json()["fields"]
    assert "api_key" in fields
    assert "credentials" in fields
    assert "project_id" in fields


def test_auth_catalog_unknown_provider_404():
    client = _make_client(_admin_user)
    response = client.get("/api/v1/auth/catalog/does-not-exist")
    assert response.status_code == 404


@patch("app.routers.auth.auth_service.upsert_provider_auth", side_effect=_upsert)
@patch("app.routers.auth.auth_service.get_provider_auth", side_effect=_get)
@patch("app.routers.auth.auth_service.list_configured_providers", side_effect=_configured)
@patch("app.routers.auth.auth_service.delete_provider_auth", side_effect=_delete)
def test_post_get_configured_delete_flow(_delete_m, _cfg_m, _get_m, _upsert_m):
    client = _make_client(_admin_user)

    created = client.post(
        "/api/v1/auth",
        json={"provider": "openai", "auth": {"api_key": "sk-secret-key-1234"}},
    )
    assert created.status_code == 201
    assert created.json()["provider"] == "openai"
    assert created.json()["auth"]["api_key"] == "sk-secret-key-1234"

    configured = client.get("/api/v1/auth/configured")
    assert configured.status_code == 200
    assert configured.json() == ["openai"]

    fetched = client.get("/api/v1/auth/openai")
    assert fetched.status_code == 200
    assert fetched.json()["auth"]["api_key"] == "sk-secret-key-1234"

    deleted = client.delete("/api/v1/auth/openai")
    assert deleted.status_code == 200
    assert client.get("/api/v1/auth/configured").json() == []
    assert client.get("/api/v1/auth/openai").status_code == 404


@patch("app.routers.auth.auth_service.upsert_provider_auth", side_effect=_upsert)
def test_member_cannot_write(_upsert_m):
    client = _make_client(_member_user)
    response = client.post(
        "/api/v1/auth",
        json={"provider": "openai", "auth": {"api_key": "sk-test"}},
    )
    assert response.status_code == 403


@patch("app.routers.auth.auth_service.upsert_provider_auth", side_effect=_upsert)
@patch("app.routers.auth.auth_service.get_provider_auth", side_effect=_get)
def test_member_sees_masked_secrets(_get_m, _upsert_m):
    admin = _make_client(_admin_user)
    admin.post(
        "/api/v1/auth",
        json={"provider": "openai", "auth": {"api_key": "sk-secret-key-1234"}},
    )
    member = _make_client(_member_user)
    response = member.get("/api/v1/auth/openai")
    assert response.status_code == 200
    key = response.json()["auth"]["api_key"]
    assert key.endswith("1234")
    assert key.startswith("*")


@patch("app.routers.auth.auth_service.upsert_provider_auth", side_effect=_upsert)
def test_google_accepts_secret_fields_only(_upsert_m):
    client = _make_client(_admin_user)
    response = client.post(
        "/api/v1/auth",
        json={
            "provider": "google",
            "auth": {
                "api_key": "ai-studio-key",
                "credentials": '{"type":"service_account"}',
            },
        },
    )
    assert response.status_code == 201
    auth_body = response.json()["auth"]
    assert auth_body["api_key"] == "ai-studio-key"
    assert "credentials" in auth_body
    assert "project_id" not in auth_body


@patch("app.routers.auth.auth_service.upsert_provider_auth", side_effect=_upsert)
def test_google_rejects_non_secret_project_id(_upsert_m):
    client = _make_client(_admin_user)
    response = client.post(
        "/api/v1/auth",
        json={
            "provider": "google",
            "auth": {
                "api_key": "ai-studio-key",
                "project_id": "my-project",
            },
        },
    )
    assert response.status_code == 422


@patch("app.routers.auth.auth_service.upsert_provider_auth", side_effect=_upsert)
def test_unknown_auth_field_is_422(_upsert_m):
    client = _make_client(_admin_user)
    response = client.post(
        "/api/v1/auth",
        json={"provider": "openai", "auth": {"api_key": "sk", "extra": "nope"}},
    )
    assert response.status_code == 422


def test_service_credential_not_in_catalog_but_fetchable():
    client = _make_client(_admin_user)
    catalog = client.get("/api/v1/auth/catalog").json()
    assert not any(k.startswith("voicera_target") for k in catalog)
    for name in ("voicera_target.staging", "voicera_target.adopter-1"):
        response = client.get(f"/api/v1/auth/catalog/{name}")
        assert response.status_code == 200
        body = response.json()
        assert body["provider"] == name
        assert body["secrets"] == ["token"]


def test_voicera_target_invalid_names_404():
    client = _make_client(_admin_user)
    bad_names = (
        "voicera_target",
        "voicera_target.",
        "voicera_target.A",
        "voicera_target..x",
        "voicera_target.a/b",
        f"voicera_target.{'a' * 41}",
    )
    for name in bad_names:
        assert client.get(f"/api/v1/auth/catalog/{name}").status_code == 404
        resp = client.post(
            "/api/v1/auth",
            json={"provider": name, "auth": {"token": "x"}},
        )
        assert resp.status_code == 404


@patch("app.routers.auth.auth_service.upsert_provider_auth", side_effect=_upsert)
@patch("app.routers.auth.auth_service.get_provider_auth", side_effect=_get)
@patch("app.routers.auth.auth_service.delete_provider_auth", side_effect=_delete)
def test_voicera_target_store_read_mask_delete(_delete_m, _get_m, _upsert_m):
    admin = _make_client(_admin_user)
    created = admin.post(
        "/api/v1/auth",
        json={"provider": "voicera_target.staging", "auth": {"token": "tok-secret-1234"}},
    )
    assert created.status_code == 201
    created_token = created.json()["auth"]["token"]
    assert created_token.startswith("*") and created_token.endswith("1234")
    admin_token = admin.get("/api/v1/auth/voicera_target.staging").json()["auth"]["token"]
    assert admin_token.startswith("*") and admin_token.endswith("1234")
    masked = _make_client(_member_user).get("/api/v1/auth/voicera_target.staging")
    token = masked.json()["auth"]["token"]
    assert token.startswith("*") and token.endswith("1234")
    assert admin.delete("/api/v1/auth/voicera_target.staging").status_code == 200
    assert admin.get("/api/v1/auth/voicera_target.staging").status_code == 404


@patch("app.routers.auth.auth_service.upsert_provider_auth", side_effect=_upsert)
@patch("app.routers.auth.auth_service.get_provider_auth", side_effect=_get)
def test_voicera_target_bot_user_gets_masked_token(_get_m, _upsert_m):
    admin = _make_client(_admin_user)
    admin.post(
        "/api/v1/auth",
        json={"provider": "voicera_target.staging", "auth": {"token": "tok-secret-1234"}},
    )
    bot = _make_client(_bot_user)
    token = bot.get("/api/v1/auth/voicera_target.staging").json()["auth"]["token"]
    assert token.startswith("*") and token.endswith("1234")


@patch("app.routers.auth.auth_service.upsert_provider_auth", side_effect=_upsert)
@patch("app.routers.auth.auth_service.get_provider_auth", side_effect=_get)
def test_non_voicera_target_still_unmasked_for_admin(_get_m, _upsert_m):
    admin = _make_client(_admin_user)
    created = admin.post(
        "/api/v1/auth",
        json={"provider": "openai", "auth": {"api_key": "sk-admin-key-5678"}},
    )
    assert created.status_code == 201
    assert created.json()["auth"]["api_key"] == "sk-admin-key-5678"
    fetched = admin.get("/api/v1/auth/openai")
    assert fetched.status_code == 200
    assert fetched.json()["auth"]["api_key"] == "sk-admin-key-5678"


@patch("app.auth.settings.INTERNAL_API_KEY", "internal-secret")
@patch("app.routers.auth.auth_service.upsert_provider_auth", side_effect=_upsert)
@patch("app.routers.auth.auth_service.get_provider_auth", side_effect=_get)
def test_internal_auth_returns_full_token_with_api_key(_get_m, _upsert_m):
    admin = _make_client(_admin_user)
    admin.post(
        "/api/v1/auth",
        json={"provider": "voicera_target.staging", "auth": {"token": "tok-secret-1234"}},
    )
    response = admin.get(
        "/api/v1/auth/internal/voicera_target.staging",
        params={"org_id": "org-1"},
        headers={"X-API-Key": "internal-secret"},
    )
    assert response.status_code == 200
    assert response.json()["auth"]["token"] == "tok-secret-1234"


@patch("app.auth.settings.INTERNAL_API_KEY", "internal-secret")
@patch("app.routers.auth.auth_service.get_provider_auth", side_effect=_get)
def test_internal_auth_rejects_missing_or_wrong_api_key(_get_m):
    client = _make_client(_admin_user)
    no_header = client.get(
        "/api/v1/auth/internal/voicera_target.staging",
        params={"org_id": "org-1"},
    )
    assert no_header.status_code == 401
    wrong_key = client.get(
        "/api/v1/auth/internal/voicera_target.staging",
        params={"org_id": "org-1"},
        headers={"X-API-Key": "wrong-key"},
    )
    assert wrong_key.status_code == 401


@patch("app.auth.settings.INTERNAL_API_KEY", "internal-secret")
@patch("app.routers.auth.auth_service.get_provider_auth", side_effect=_get)
def test_internal_auth_404_unknown_or_missing(_get_m):
    client = _make_client(_admin_user)
    headers = {"X-API-Key": "internal-secret"}
    unknown = client.get(
        "/api/v1/auth/internal/voicera_target.A",
        params={"org_id": "org-1"},
        headers=headers,
    )
    assert unknown.status_code == 404
    missing = client.get(
        "/api/v1/auth/internal/voicera_target.staging",
        params={"org_id": "org-1"},
        headers=headers,
    )
    assert missing.status_code == 404


@patch("app.routers.auth.auth_service.upsert_provider_auth", side_effect=_upsert)
def test_voicera_target_unknown_field_is_422(_upsert_m):
    client = _make_client(_admin_user)
    response = client.post(
        "/api/v1/auth",
        json={"provider": "voicera_target.staging", "auth": {"token": "x", "extra": "y"}},
    )
    assert response.status_code == 422
