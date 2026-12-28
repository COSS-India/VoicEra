"""Tests for BackendClient.get_provider_auth_internal."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from apps.runtime.services import backend as backend_module
from apps.runtime.services.backend import BackendClient, BackendError


def _patch_transport(monkeypatch: pytest.MonkeyPatch, handler) -> None:
    real_client = httpx.AsyncClient
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        backend_module.httpx,
        "AsyncClient",
        lambda **kwargs: real_client(transport=transport, **kwargs),
    )


def test_get_provider_auth_internal_sends_api_key_and_returns_auth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("API_BASE_URL", "http://api.test/api/v1/")
    monkeypatch.setenv("INTERNAL_API_KEY", "secret-internal-key")
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"auth": {"token": "tok-full-1234"}})

    _patch_transport(monkeypatch, handler)
    result = asyncio.run(
        BackendClient().get_provider_auth_internal("voicera_target.staging", "org-1")
    )

    assert result == {"token": "tok-full-1234"}
    assert len(captured) == 1
    req = captured[0]
    assert req.method == "GET"
    assert req.url.path == "/api/v1/auth/internal/voicera_target.staging"
    assert dict(req.url.params) == {"org_id": "org-1"}
    assert req.headers["X-API-Key"] == "secret-internal-key"


def test_get_provider_auth_internal_quotes_provider_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("API_BASE_URL", "http://api.test/api/v1")
    monkeypatch.setenv("INTERNAL_API_KEY", "secret-internal-key")
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"auth": {"token": "tok"}})

    _patch_transport(monkeypatch, handler)
    asyncio.run(
        BackendClient().get_provider_auth_internal("voicera_target.a/b?c=1", "org-1")
    )

    assert captured[0].url.raw_path.startswith(
        b"/api/v1/auth/internal/voicera_target.a%2Fb%3Fc%3D1"
    )


@pytest.mark.parametrize("status_code", [404, 500])
def test_get_provider_auth_internal_raises_on_error_status(
    monkeypatch: pytest.MonkeyPatch,
    status_code: int,
) -> None:
    monkeypatch.setenv("API_BASE_URL", "http://api.test/api/v1")
    monkeypatch.setenv("INTERNAL_API_KEY", "secret-internal-key")

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, text="boom")

    _patch_transport(monkeypatch, handler)
    with pytest.raises(BackendError):
        asyncio.run(
            BackendClient().get_provider_auth_internal("voicera_target.staging", "org-1")
        )


def test_get_provider_auth_internal_missing_api_key_skips_http(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("API_BASE_URL", "http://api.test/api/v1")
    monkeypatch.delenv("INTERNAL_API_KEY", raising=False)
    called = False

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, json={"auth": {"token": "tok"}})

    _patch_transport(monkeypatch, handler)
    with pytest.raises(BackendError):
        asyncio.run(
            BackendClient().get_provider_auth_internal("voicera_target.staging", "org-1")
        )
    assert not called


def test_get_provider_auth_internal_rejects_non_dict_auth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("API_BASE_URL", "http://api.test/api/v1")
    monkeypatch.setenv("INTERNAL_API_KEY", "secret-internal-key")

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"auth": "not-a-dict"})

    _patch_transport(monkeypatch, handler)
    with pytest.raises(BackendError):
        asyncio.run(
            BackendClient().get_provider_auth_internal("voicera_target.staging", "org-1")
        )
