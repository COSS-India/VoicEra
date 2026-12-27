"""Local providers follow the model-server's slot list, and survive it being unreachable."""

from __future__ import annotations

import pytest

from apps.providers import availability
from apps.providers.registry import load_providers

load_providers()  # fills LOCAL_GATEWAY_MODELS
LOCAL, SLOT = next(iter(availability.LOCAL_GATEWAY_MODELS.items()))


@pytest.fixture(autouse=True)
def _fresh_cache(monkeypatch):
    monkeypatch.setattr(availability, "_cache_at", 0.0)
    monkeypatch.setattr(availability, "_last_good", None)
    monkeypatch.setattr(availability, "_CACHE_TTL_S", 0.0)


def _source(monkeypatch, fetched):
    monkeypatch.setattr(availability, "_fetch_deployed_ids", lambda: fetched)
    return availability.auth_source(LOCAL, set(), set())


def test_offered_only_while_deployed(monkeypatch):
    assert _source(monkeypatch, frozenset({SLOT})) == "local"
    assert _source(monkeypatch, frozenset()) is None


def test_failed_probe_keeps_the_last_good_list(monkeypatch):
    assert _source(monkeypatch, frozenset()) is None
    assert _source(monkeypatch, None) is None  # still the last good (empty) list


def test_never_answered_shows_local_providers(monkeypatch):
    assert _source(monkeypatch, None) == "local"
