"""Request emails reach services in one canonical form, and risky forms are refused."""

from __future__ import annotations

import pytest
from app.auth import BOT_SERVICE_EMAIL
from app.models.schemas import NormalizedEmail
from app.services.try_agent import PREVIEW_CREATOR
from pydantic import TypeAdapter, ValidationError

_email = TypeAdapter(NormalizedEmail)


@pytest.mark.parametrize(
    ("raw", "canonical"),
    [
        ("  Foo@Example.COM ", "foo@example.com"),
        ("Bob <bob@example.com>", "bob@example.com"),
        ("a+tag@gmail.com", "a+tag@gmail.com"),
        ("a@ＥＸＡＭＰＬＥ.com", "a@example.com"),
        # Unicode and punycode spellings of one domain store the same way.
        ("a@münchen.de", "a@xn--mnchen-3ya.de"),
        ("a@XN--MNCHEN-3YA.DE", "a@xn--mnchen-3ya.de"),
        # A look-alike of apple.com stays visibly different.
        ("a@xn--80ak6aa92e.com", "a@xn--80ak6aa92e.com"),
        ("x" * 64 + "@example.com", "x" * 64 + "@example.com"),
    ],
)
def test_emails_are_canonicalised(raw, canonical):
    assert _email.validate_python(raw) == canonical


@pytest.mark.parametrize(
    "raw",
    [
        "pаypal@example.com",  # Cyrillic а
        "üser@example.com",
        "x" * 65 + "@example.com",
        "a@localhost",
        '"a b"@example.com',
        "a@[192.0.2.1]",
        "a@example.com\nBcc: b@example.com",
        "",
    ],
)
def test_risky_or_invalid_emails_are_refused(raw):
    with pytest.raises(ValidationError):
        _email.validate_python(raw)



@pytest.mark.parametrize(
    "raw",
    [BOT_SERVICE_EMAIL, PREVIEW_CREATOR, "Bot@Voicera.Internal", "anyone@mail.voicera.internal"],
)
def test_service_addresses_are_reserved(raw):
    """RBAC trusts the bot by address, so no person may hold a service identity."""
    with pytest.raises(ValidationError, match="reserved"):
        _email.validate_python(raw)


def test_lookalike_domains_of_the_reserved_one_stay_allowed():
    assert _email.validate_python("a@notvoicera.internal") == "a@notvoicera.internal"
