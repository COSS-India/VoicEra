"""Ensure ``app`` and ``apps`` imports resolve when tests run from the repo root."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

import pytest

API_ROOT = Path(__file__).resolve().parents[1]
VOICERA_ROOT = Path(__file__).resolve().parents[3]

for path in (str(API_ROOT), str(VOICERA_ROOT)):
    if path not in sys.path:
        sys.path.insert(0, path)



@pytest.fixture(autouse=True)
def _no_real_email(monkeypatch: pytest.MonkeyPatch):
    """Start every test with email off and sign-up verification off, whatever the
    developer's .env says, so no test reaches a real provider. Tests that need
    email use ``mail_outbox``; tests of verification switch it on themselves."""
    from app.config import settings

    for name, value in (("EMAIL_PROVIDER", "none"), ("EMAIL_VERIFICATION_REQUIRED", "false")):
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "none")
    monkeypatch.setattr(settings, "EMAIL_VERIFICATION_REQUIRED", False)


@pytest.fixture
def vault_env(monkeypatch: pytest.MonkeyPatch):
    """Configure a fresh two-version vault keyring (v1 active) for one test."""
    from app.config import get_settings
    from app.services.secure.keys import generate_key

    keys = {"v1": generate_key(), "v2": generate_key()}
    monkeypatch.setenv("SECURE_VAULT_KEYS", f"v1:{keys['v1']}")
    monkeypatch.setenv("SECURE_VAULT_ACTIVE_KEY_VERSION", "v1")
    monkeypatch.setenv("SECURE_VAULT_INDEX_KEY", generate_key())
    monkeypatch.setenv("SECURE_SERVICE_CREDENTIALS", "")
    get_settings.cache_clear()
    yield keys
    get_settings.cache_clear()


@pytest.fixture
def secure_db(monkeypatch: pytest.MonkeyPatch):
    """In-memory Mongo with the VoicEra Secure collections and indexes."""
    import mongomock

    from app import database as database_module
    from app.services.secure import security_audit, tenant_keys
    from app.services.secure.vault_repository import ensure_indexes

    client = mongomock.MongoClient()
    db = client["voicera_secure_test"]
    monkeypatch.setattr(database_module.mongodb, "database", db)
    monkeypatch.setattr(database_module.mongodb, "client", client)
    ensure_indexes(db)
    security_audit.ensure_indexes(db)
    tenant_keys.ensure_indexes(db)
    tenant_keys.invalidate()
    yield db
    tenant_keys.invalidate()


@pytest.fixture
def mail_outbox(monkeypatch: pytest.MonkeyPatch):
    """Every email the app sends, captured by a fake provider instead of a real one."""
    from app.config import settings
    from app.services import mail

    outbox: list = []

    class FakeSender:
        name = "fake"

        def __init__(self, _settings, identity) -> None:
            self.identity = identity

        def configured(self) -> bool:
            return True

        def send(self, message):
            outbox.append(message)
            return f"fake-{len(outbox)}"

    monkeypatch.setitem(mail.PROVIDERS, "fake", FakeSender)
    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "fake")
    monkeypatch.setattr(settings, "EMAIL_FROM_ADDRESS", "noreply@voicera.test")
    return outbox


class _EventLoopEmitDetector(logging.Handler):
    def __init__(self, message: str) -> None:
        super().__init__(level=logging.ERROR)
        self.message = message
        self.seen = False

    def emit(self, record: logging.LogRecord) -> None:
        if record.getMessage() == self.message:
            self.seen = True


@pytest.fixture(autouse=True)
def eventlog_loop_guard():
    """Fail any test in which ``emit()`` blocked the event loop.

    Uses its own handler on the ``voicera.eventlog`` logger rather than
    ``caplog.set_level``, which would raise caplog's capture level for every test.
    A test that triggers the warning on purpose requests this fixture and resets
    ``seen``.
    """
    from app.services.eventlog import EVENT_LOOP_WARNING

    detector = _EventLoopEmitDetector(EVENT_LOOP_WARNING)
    logger = logging.getLogger("voicera.eventlog")
    logger.addHandler(detector)
    try:
        yield detector
    finally:
        logger.removeHandler(detector)
    if detector.seen:
        pytest.fail("eventlog.emit() was called on the event loop thread")
