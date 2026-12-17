"""The provider-neutral email layer and its adapters. No test reaches a real provider."""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import ClassVar

import pytest
from botocore.stub import Stubber
from mailtrap.exceptions import APIError

from app.config import Settings, settings
from app.services import mail
from app.services.mail import mailtrap as mailtrap_module
from app.services.mail import ses as ses_module
from app.services.mail.base import EmailError, EmailMessage, SenderIdentity
from app.services.mail.mailtrap import MailtrapSender
from app.services.mail.ses import SesSender

RECIPIENT = "asha.rao@example.org"
MESSAGE = EmailMessage(
    to=RECIPIENT,
    subject="482913 is your VoicEra code",
    html="<p>482913</p>",
    text="482913",
    tag="sign-in-code",
)
IDENTITY = SenderIdentity(address="noreply@voicera.world", name="VoicEra", reply_to="support@voicera.world")


def _settings(**overrides):
    values = {"MAILTRAP_API_TOKEN": "", "MAILTRAP_SANDBOX_ID": "", "SES_REGION": "", "SES_CONFIGURATION_SET": ""}
    values.update(overrides)
    return SimpleNamespace(**values)


# --- Mailtrap -----------------------------------------------------------------------------


class _MailtrapStub:
    instances: ClassVar[list[_MailtrapStub]] = []
    error: ClassVar[Exception | None] = None

    def __init__(self, **kwargs) -> None:
        self.kwargs = kwargs
        self.mail = None
        _MailtrapStub.instances.append(self)

    def send(self, mail):
        self.mail = mail
        if _MailtrapStub.error is not None:
            raise _MailtrapStub.error
        return {"success": True, "message_ids": ["mt-1"]}


@pytest.fixture
def mailtrap_stub(monkeypatch):
    _MailtrapStub.instances = []
    _MailtrapStub.error = None
    monkeypatch.setattr(mailtrap_module, "MailtrapClient", _MailtrapStub)
    return _MailtrapStub


def _mailtrap_sends_the_message(stub) -> None:
    sender = MailtrapSender(_settings(MAILTRAP_API_TOKEN="token"), IDENTITY)
    assert sender.configured() and sender.send(MESSAGE) == "mt-1"
    mail_sent = stub.instances[-1].mail
    assert mail_sent.to[0].email == RECIPIENT
    assert (mail_sent.sender.email, mail_sent.sender.name) == ("noreply@voicera.world", "VoicEra")
    assert mail_sent.reply_to.email == "support@voicera.world"
    assert (mail_sent.subject, mail_sent.text, mail_sent.html) == (MESSAGE.subject, MESSAGE.text, MESSAGE.html)
    assert mail_sent.category == "sign-in-code"

    stub.error = APIError(500, ["upstream failed"])
    with pytest.raises(EmailError) as caught:
        sender.send(MESSAGE)
    assert caught.value.status == 500 and RECIPIENT not in str(caught.value)


def test_mailtrap_without_a_token_isnt_configured():
    assert MailtrapSender(_settings(), IDENTITY).configured() is False


def test_mailtrap_testing_inbox(mailtrap_stub):
    MailtrapSender(_settings(MAILTRAP_API_TOKEN="token", MAILTRAP_SANDBOX_ID="123"), IDENTITY).send(MESSAGE)
    assert mailtrap_stub.instances[-1].kwargs["sandbox"] is True
    assert mailtrap_stub.instances[-1].kwargs["sandbox_id"] == "123"


# --- Amazon SES -----------------------------------------------------------------------------


def _forget_credentials(monkeypatch) -> None:
    monkeypatch.setattr(ses_module, "_credentials_found", False)
    monkeypatch.setattr(ses_module, "_credentials_checked_at", float("-inf"))


@pytest.fixture
def ses_client(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setattr(ses_module, "_clients", {})
    _forget_credentials(monkeypatch)
    client = ses_module._client("ap-south-1")
    with Stubber(client) as stubber:
        yield stubber


def _ses_sends_the_message(stubber) -> None:
    sender = SesSender(_settings(SES_REGION="ap-south-1", SES_CONFIGURATION_SET="voicera-default"), IDENTITY)
    expected = {
        "FromEmailAddress": "VoicEra <noreply@voicera.world>",
        "Destination": {"ToAddresses": [RECIPIENT]},
        "ReplyToAddresses": ["support@voicera.world"],
        "Content": {
            "Simple": {
                "Subject": {"Data": MESSAGE.subject, "Charset": "UTF-8"},
                "Body": {
                    "Text": {"Data": MESSAGE.text, "Charset": "UTF-8"},
                    "Html": {"Data": MESSAGE.html, "Charset": "UTF-8"},
                },
            }
        },
        "EmailTags": [{"Name": "type", "Value": "sign-in-code"}],
        "ConfigurationSetName": "voicera-default",
    }
    stubber.add_response("send_email", {"MessageId": "ses-1"}, expected)
    assert sender.configured() and sender.send(MESSAGE) == "ses-1"

    stubber.add_client_error("send_email", service_error_code="MessageRejected", http_status_code=400)
    with pytest.raises(EmailError) as caught:
        sender.send(MESSAGE)
    assert (caught.value.reason, caught.value.status) == ("MessageRejected", 400)
    assert RECIPIENT not in str(caught.value)


def test_ses_without_aws_credentials_isnt_configured(monkeypatch):
    """Otherwise the sign-in page would offer codes that can never be sent."""
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", "/nonexistent")
    monkeypatch.setenv("AWS_CONFIG_FILE", "/nonexistent")
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    _forget_credentials(monkeypatch)
    assert SesSender(_settings(SES_REGION="ap-south-1"), IDENTITY).configured() is False


def test_ses_with_half_set_aws_credentials_isnt_configured(monkeypatch):
    """boto3 raises for a key without its secret; that must turn SES off, not stop the API."""
    for name in ("AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", "/nonexistent")
    monkeypatch.setenv("AWS_CONFIG_FILE", "/nonexistent")
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    _forget_credentials(monkeypatch)
    assert SesSender(_settings(SES_REGION="ap-south-1"), IDENTITY).configured() is False


def test_ses_looks_for_credentials_again_a_minute_after_a_failure(monkeypatch):
    """A role lookup that fails at boot must not leave SES off until a restart."""
    import boto3

    _forget_credentials(monkeypatch)
    found = iter([None, object()])
    lookups = []

    class FakeSession:
        def get_credentials(self):
            lookups.append(1)
            return next(found)

    monkeypatch.setattr(boto3, "Session", FakeSession)
    sender = SesSender(_settings(SES_REGION="ap-south-1"), IDENTITY)
    assert sender.configured() is False
    assert sender.configured() is False
    assert len(lookups) == 1  # not looked up again within the minute
    monkeypatch.setattr(ses_module, "_credentials_checked_at", float("-inf"))  # a minute later
    assert sender.configured() is True
    assert sender.configured() is True
    assert len(lookups) == 2  # a success is kept


def test_ses_without_a_region_isnt_configured():
    assert SesSender(_settings(), IDENTITY).configured() is False


# --- Shared adapter tests -------------------------------------------------------------------

CONTRACT = {"mailtrap": ("mailtrap_stub", _mailtrap_sends_the_message), "ses": ("ses_client", _ses_sends_the_message)}


def test_every_provider_has_adapter_tests():
    assert set(CONTRACT) == set(mail.PROVIDERS)


@pytest.mark.parametrize("provider", sorted(CONTRACT))
def test_adapter_maps_the_message_and_errors(provider, request):
    fixture, check = CONTRACT[provider]
    check(request.getfixturevalue(fixture))


# --- The facade -------------------------------------------------------------------------------


def test_none_and_unknown_providers_leave_email_off(monkeypatch):
    monkeypatch.setattr(settings, "EMAIL_FROM_ADDRESS", "noreply@voicera.world")
    for name in ("none", "", "sendgrid"):
        monkeypatch.setattr(settings, "EMAIL_PROVIDER", name)
        assert mail.is_configured() is False
        assert mail.send(MESSAGE) is False
    with pytest.raises(RuntimeError, match="isn't a known provider"):
        mail.check_configuration()


def test_verification_without_email_stops_startup(monkeypatch):
    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "none")
    monkeypatch.setattr(settings, "EMAIL_VERIFICATION_REQUIRED", True)
    with pytest.raises(RuntimeError, match="nobody could sign up"):
        mail.check_configuration()


def test_a_provider_missing_its_settings_only_warns_at_startup(monkeypatch, caplog):
    """A fresh install has EMAIL_PROVIDER=mailtrap and no token; it must still start."""
    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "mailtrap")
    monkeypatch.setattr(settings, "MAILTRAP_API_TOKEN", "")
    monkeypatch.setattr(settings, "EMAIL_VERIFICATION_REQUIRED", False)
    with caplog.at_level(logging.WARNING):
        mail.check_configuration()
    assert "missing its settings" in caplog.text


@pytest.mark.parametrize("bad", ["try.voicera.world", "ftp://try.voicera.world", "https://", ""])
def test_email_with_a_frontend_url_that_cant_make_links_stops_startup(monkeypatch, mail_outbox, bad):
    """Reset and invitation links are built on it; a relative or empty base sends broken links."""
    monkeypatch.setattr(settings, "FRONTEND_URL", bad)
    with pytest.raises(RuntimeError, match="FRONTEND_URL"):
        mail.check_configuration()


def test_the_frontend_url_isnt_checked_while_email_is_off(monkeypatch):
    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "none")
    monkeypatch.setattr(settings, "FRONTEND_URL", "")
    mail.check_configuration()


def test_email_needs_the_provider_settings_and_a_sender(monkeypatch):
    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "mailtrap")
    monkeypatch.setattr(settings, "MAILTRAP_API_TOKEN", "token")
    monkeypatch.setattr(settings, "EMAIL_FROM_ADDRESS", "")
    assert mail.is_configured() is False
    monkeypatch.setattr(settings, "EMAIL_FROM_ADDRESS", "noreply@voicera.world")
    assert mail.is_configured() is True
    monkeypatch.setattr(settings, "MAILTRAP_API_TOKEN", "")
    assert mail.is_configured() is False


def test_a_failed_send_returns_false_and_logs_no_address(monkeypatch, caplog):
    class Failing:
        name = "failing"

        def __init__(self, _settings, _identity) -> None:
            pass

        def configured(self) -> bool:
            return True

        def send(self, message):
            raise EmailError("failing", "Throttling", 429)

    monkeypatch.setitem(mail.PROVIDERS, "failing", Failing)
    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "failing")
    monkeypatch.setattr(settings, "EMAIL_FROM_ADDRESS", "noreply@voicera.world")
    with caplog.at_level(logging.INFO):
        assert mail.send(MESSAGE) is False
    assert "Throttling" in caplog.text and RECIPIENT not in caplog.text and "482913" not in caplog.text


def test_sent_emails_are_logged_without_the_address(mail_outbox, caplog):
    with caplog.at_level(logging.INFO):
        assert mail.send(MESSAGE) is True
    assert mail_outbox == [MESSAGE]
    assert "sign-in-code" in caplog.text and RECIPIENT not in caplog.text


def test_old_mailtrap_sender_names_still_work(monkeypatch):
    for name in ("EMAIL_FROM_ADDRESS", "EMAIL_FROM_NAME", "MAILTRAP_FROM_EMAIL", "MAILTRAP_FROM_NAME"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MAILTRAP_FROM_EMAIL", "old@voicera.world")
    monkeypatch.setenv("MAILTRAP_FROM_NAME", "Old name")
    old = Settings(_env_file=None)
    assert (old.EMAIL_FROM_ADDRESS, old.EMAIL_FROM_NAME) == ("old@voicera.world", "Old name")
    monkeypatch.setenv("EMAIL_FROM_ADDRESS", "noreply@voicera.world")
    assert Settings(_env_file=None).EMAIL_FROM_ADDRESS == "noreply@voicera.world"
