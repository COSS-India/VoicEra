"""Mailtrap adapter, on the official Mailtrap SDK."""

from __future__ import annotations

from typing import Any

from mailtrap import Address, Mail, MailtrapClient
from mailtrap.exceptions import APIError, MailtrapError

from app.services.mail.base import EmailError, EmailMessage, SenderIdentity


class MailtrapSender:
    """Sends through Mailtrap Email Sending, or a Mailtrap testing inbox when
    MAILTRAP_SANDBOX_ID is set. The SDK's HTTP timeout is fixed at 30 seconds."""

    name = "mailtrap"

    def __init__(self, settings: Any, identity: SenderIdentity) -> None:
        self._token = (settings.MAILTRAP_API_TOKEN or "").strip()
        self._sandbox_id = (settings.MAILTRAP_SANDBOX_ID or "").strip()
        self._identity = identity

    def configured(self) -> bool:
        return bool(self._token)

    def send(self, message: EmailMessage) -> str | None:
        mail = Mail(
            sender=Address(email=self._identity.address, name=self._identity.name or None),
            to=[Address(email=message.to)],
            reply_to=Address(email=self._identity.reply_to) if self._identity.reply_to else None,
            subject=message.subject,
            text=message.text,
            html=message.html,
            category=message.tag,
        )
        client = MailtrapClient(
            token=self._token,
            sandbox=bool(self._sandbox_id),
            sandbox_id=self._sandbox_id or None,
        )
        try:
            response = client.send(mail)
        except APIError as exc:
            raise EmailError(self.name, type(exc).__name__, getattr(exc, "status", None)) from exc
        except MailtrapError as exc:
            raise EmailError(self.name, type(exc).__name__) from exc
        except Exception as exc:  # network errors from the SDK's HTTP client
            raise EmailError(self.name, type(exc).__name__) from exc
        ids = response.get("message_ids") if isinstance(response, dict) else None
        return str(ids[0]) if ids else None
