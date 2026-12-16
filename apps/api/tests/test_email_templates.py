"""E1-E3: copy, links, plain-text versions, and escaping of user-controlled values."""

from __future__ import annotations

import pytest

from app.config import settings
from app.services.mail import templates


@pytest.fixture(autouse=True)
def frontend(monkeypatch):
    monkeypatch.setattr(settings, "FRONTEND_URL", "https://try.voicera.world")


def test_sign_in_code_email():
    message = templates.code_email("asha@example.org", "482913", "signin", expires_minutes=10)
    assert message.subject == "482913 is your VoicEra code" and message.tag == "sign-in-code"
    assert "Your sign-in code" in message.html and "482913" in message.html
    assert "nobody can sign in without the code" in message.text and "482913" in message.text
    assert "expires in 10 minutes" in message.text
    assert "entered on try.voicera.world" in message.html and "entered on try.voicera.world" in message.text


def test_sign_up_code_email():
    message = templates.code_email("asha@example.org", "482913", "signup", expires_minutes=10)
    assert message.tag == "sign-up-code" and message.subject == "482913 is your VoicEra code"
    for version in (message.html, message.text):
        assert "Confirm your email" in version and "482913" in version
        assert "Enter this code on the VoicEra sign-up page to verify your email address." in version
        assert "This code expires in 10 minutes and can only be used once." in version
        assert "If you didn't request this code, you can ignore this email." in version.replace("&#x27;", "'")
        assert "VoicEra · An initiative of AI4Inclusion" in version
        assert "This email was sent because this address was entered during a VoicEra sign-up." in version


def test_reset_email():
    url = "https://try.voicera.world/reset-password?token=abc"
    message = templates.reset_email("asha@example.org", url, expires_hours=1)
    assert message.subject == "Reset your VoicEra password" and message.tag == "password-reset"
    assert "Choose a new password" in message.html and "expires in 1 hour." in message.text
    assert url in message.text and message.html.count(url) == 3  # button, written out, link text


def test_invitation_email_escapes_user_controlled_values():
    org = 'Helpline <a href="https://evil.example">Verify your account</a>'
    message = templates.invitation_email(
        "asha@example.org",
        inviter="Ravi <b>Kumar</b>",
        org_name=org,
        role_label="Admin",
        url="https://try.voicera.world/signup?invite=tok",
        expires_days=7,
    )
    assert '<a href="https://evil.example"' not in message.html and "<b>Kumar</b>" not in message.html
    assert "&lt;a href=&quot;https://evil.example&quot;&gt;" in message.html
    assert message.subject.startswith("Ravi <b>Kumar</b> invited you to Helpline") and message.tag == "invitation"
    assert "expires in 7 days" in message.text and "https://try.voicera.world/signup?invite=tok" in message.text


def test_subject_values_are_one_line_and_short():
    message = templates.invitation_email(
        "asha@example.org",
        inviter="Ravi\r\nBcc: someone@example.org",
        org_name="A" * 150,
        role_label="Viewer",
        url="https://try.voicera.world/signup?invite=tok",
        expires_days=7,
    )
    assert "\n" not in message.subject and "\r" not in message.subject
    assert "A" * 80 not in message.subject and "…" in message.subject


@pytest.mark.parametrize(
    "message",
    [
        templates.code_email("a@example.org", "123456", "signin", expires_minutes=10),
        templates.reset_email("a@example.org", "https://x.example/r", expires_hours=1),
        templates.invitation_email(
            "a@example.org", inviter="R", org_name="O", role_label="Admin", url="https://x.example/i", expires_days=7
        ),
    ],
)
def test_every_email_has_both_versions_and_the_footer(message):
    assert message.html.startswith("<!DOCTYPE html>") and message.text.strip()
    assert "An initiative of AI4Inclusion" in message.html and "An initiative of AI4Inclusion" in message.text


def test_every_email_shows_the_logo_from_the_site():
    messages = [
        templates.code_email("a@example.org", "123456", "signup", expires_minutes=10),
        templates.reset_email("a@example.org", "https://try.voicera.world/r", expires_hours=1),
        templates.invitation_email(
            "a@example.org", inviter="R", org_name="O", role_label="Admin", url="https://try.voicera.world/i", expires_days=7
        ),
    ]
    for message in messages:
        assert '<img src="https://try.voicera.world/email/voicera-logo.png" alt=""' in message.html


def _preview(html: str) -> str:
    """The hidden inbox preview line, without the filler after it."""
    start = html.index('opacity:0;">') + len('opacity:0;">')
    return html[start : html.index(" &#847;", start)]


def test_every_email_sets_its_inbox_preview():
    code = templates.code_email("a@example.org", "123456", "signin", expires_minutes=10)
    reset = templates.reset_email("a@example.org", "https://try.voicera.world/r", expires_hours=1)
    invite = templates.invitation_email(
        "a@example.org", inviter="Ravi", org_name="O", role_label="Admin", url="https://try.voicera.world/i", expires_days=7
    )
    assert _preview(code.html) == "Enter this code on the VoicEra page you came from."
    assert _preview(reset.html).startswith("This link works once and expires in 1 hour.")
    assert _preview(invite.html) == "Ravi added you as Admin. Accept to build and test voice agents with the team."
    for message in (code, reset, invite):
        assert "123456" not in _preview(message.html) and "https://" not in _preview(message.html)


def test_inbox_preview_escapes_user_controlled_values():
    message = templates.invitation_email(
        "a@example.org",
        inviter='Ravi <a href="https://evil.example">',
        org_name="O",
        role_label="Admin",
        url="https://try.voicera.world/i",
        expires_days=7,
    )
    assert _preview(message.html).startswith("Ravi &lt;a href=&quot;https://evil.example&quot;&gt; added you")


def test_layout_holds_a_fixed_column_in_outlook():
    message = templates.reset_email("a@example.org", "https://try.voicera.world/r", expires_hours=1)
    assert '<!--[if mso]><table role="presentation" width="560"' in message.html
    assert "max-width:560px" in message.html
    assert 'mso-padding-alt:0' in message.html  # button keeps its padding and click area in Outlook
