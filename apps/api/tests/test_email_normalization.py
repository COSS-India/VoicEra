"""Request emails reach services in one canonical form, and risky forms are refused."""

from __future__ import annotations

import pytest
from app.models.schemas import NormalizedEmail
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

