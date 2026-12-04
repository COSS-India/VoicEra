"""Platform-owned provider credentials and the org-first resolution order."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import patch

import pytest

from app.services import platform_auth
from app.services.platform_auth import PlatformAuthConfigError


def _set_env(monkeypatch, value: str) -> None:
    monkeypatch.setattr(platform_auth.settings, "PLATFORM_PROVIDER_AUTH", value)
    platform_auth._credentials.cache_clear()


def _stored(auth: dict[str, Any] | None):
    """Stand-in for auth_service.get_provider_auth."""

    def _get(org_id: str, provider: str) -> dict[str, Any] | None:
        if auth is None:
            return None
        return {"org_id": org_id, "provider": provider, "auth": dict(auth)}

    return _get


def teardown_function() -> None:
    platform_auth._credentials.cache_clear()


def test_unset_is_a_no_op(monkeypatch):
    _set_env(monkeypatch, "")
    assert platform_auth.providers() == frozenset()
    with patch(
        "app.services.platform_auth.auth_service.get_provider_auth",
        side_effect=_stored(None),
    ):
        assert platform_auth.resolve("org-1", "openai") is None


def test_org_credentials_win_over_platform(monkeypatch):
    _set_env(monkeypatch, json.dumps({"openai": {"api_key": "platform-key"}}))
    with patch(
        "app.services.platform_auth.auth_service.get_provider_auth",
        side_effect=_stored({"api_key": "org-key"}),
    ):
        resolved = platform_auth.resolve("org-1", "openai")
    assert resolved == ({"api_key": "org-key"}, "org")


def test_platform_fills_the_gap(monkeypatch):
    _set_env(monkeypatch, json.dumps({"openai": {"api_key": "platform-key"}}))
    with patch(
        "app.services.platform_auth.auth_service.get_provider_auth",
        side_effect=_stored(None),
    ):
        resolved = platform_auth.resolve("org-1", "openai")
    assert resolved == ({"api_key": "platform-key"}, "platform")
    assert platform_auth.providers() == frozenset({"openai"})


def test_provider_without_platform_entry_is_unresolved(monkeypatch):
    _set_env(monkeypatch, json.dumps({"openai": {"api_key": "platform-key"}}))
    with patch(
        "app.services.platform_auth.auth_service.get_provider_auth",
        side_effect=_stored(None),
    ):
        assert platform_auth.resolve("org-1", "deepgram") is None


def test_resolve_does_not_leak_the_cached_dict(monkeypatch):
    """A caller mutating the returned auth must not corrupt the process cache."""
    _set_env(monkeypatch, json.dumps({"openai": {"api_key": "platform-key"}}))
    with patch(
        "app.services.platform_auth.auth_service.get_provider_auth",
        side_effect=_stored(None),
    ):
        auth, _ = platform_auth.resolve("org-1", "openai")
        auth["api_key"] = "mutated"
        again, _ = platform_auth.resolve("org-1", "openai")
    assert again["api_key"] == "platform-key"


@pytest.mark.parametrize(
    "value",
    [
        "not json",
        json.dumps(["openai"]),
        json.dumps({"openai": "sk-not-an-object"}),
        json.dumps({"does-not-exist": {"api_key": "x"}}),
        json.dumps({"plivo": {"auth_id": "id", "auth_token": "tok"}}),
        json.dumps({"google": {"project_id": "not-a-secret"}}),
        json.dumps({"openai": {}}),
    ],
    ids=[
        "malformed-json",
        "not-an-object",
        "provider-value-not-an-object",
        "unknown-provider",
        "telephony-provider",
        "non-secret-field",
        "empty-auth",
    ],
)
def test_bad_config_aborts_startup(monkeypatch, value):
    _set_env(monkeypatch, value)
    with pytest.raises(PlatformAuthConfigError):
        platform_auth.validate_config()


def test_telephony_rejection_names_the_reason(monkeypatch):
    """Telephony provisioning is unmetered, so it must stay org-funded."""
    _set_env(monkeypatch, json.dumps({"vobiz": {"auth_id": "id", "auth_token": "tok"}}))
    with pytest.raises(PlatformAuthConfigError) as exc:
        platform_auth.validate_config()
    assert "telephony" in str(exc.value)


def test_validate_config_accepts_a_good_blob(monkeypatch):
    _set_env(monkeypatch, json.dumps({"openai": {"api_key": "platform-key"}}))
    platform_auth.validate_config()
    assert platform_auth.providers() == frozenset({"openai"})


_PLIVO = {"plivo": {"auth_id": "id", "auth_token": "tok"}}


def test_plivo_rejected_without_shared_number(monkeypatch):
    monkeypatch.setattr(platform_auth.settings, "SANDBOX_SHARED_NUMBER", "")
    _set_env(monkeypatch, json.dumps(_PLIVO))
    with pytest.raises(PlatformAuthConfigError):
        platform_auth.validate_config()


def test_plivo_accepted_with_shared_number(monkeypatch):
    monkeypatch.setattr(platform_auth.settings, "SANDBOX_SHARED_NUMBER", "+14155550123")
    _set_env(monkeypatch, json.dumps(_PLIVO))
    with patch(
        "app.services.platform_auth.auth_service.get_provider_auth",
        side_effect=_stored(None),
    ):
        resolved = platform_auth.resolve("org-1", "plivo")
    assert resolved == ({"auth_id": "id", "auth_token": "tok"}, "platform")


def test_other_telephony_provider_still_rejected_with_shared_number(monkeypatch):
    monkeypatch.setattr(platform_auth.settings, "SANDBOX_SHARED_NUMBER", "+14155550123")
    _set_env(
        monkeypatch,
        json.dumps({"go2market": {"auth_id": "id", "auth_token": "tok"}}),
    )
    with pytest.raises(PlatformAuthConfigError):
        platform_auth.validate_config()


def test_org_plivo_credentials_win_over_platform(monkeypatch):
    monkeypatch.setattr(platform_auth.settings, "SANDBOX_SHARED_NUMBER", "+14155550123")
    _set_env(monkeypatch, json.dumps(_PLIVO))
    org_auth = {"auth_id": "org-id", "auth_token": "org-tok"}
    with patch(
        "app.services.platform_auth.auth_service.get_provider_auth",
        side_effect=_stored(org_auth),
    ):
        assert platform_auth.resolve("org-1", "plivo") == (org_auth, "org")


@pytest.mark.parametrize("value", ["12345", "+0123456789", "+1415"])
def test_invalid_shared_number_fails_settings(value):
    from app.config import Settings

    with pytest.raises(Exception):
        Settings(SANDBOX_SHARED_NUMBER=value)


def test_valid_shared_number_is_stripped():
    from app.config import Settings

    assert Settings(SANDBOX_SHARED_NUMBER=" +14155550123 ").SANDBOX_SHARED_NUMBER == (
        "+14155550123"
    )
