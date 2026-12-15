"""Provider-neutral email types shared by every adapter."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class EmailMessage:
    """One transactional email: a single recipient, both bodies and a tag for stats."""

    to: str
    subject: str
    html: str
    text: str
    tag: str


@dataclass(frozen=True)
class SenderIdentity:
    """Who the email comes from, built from the EMAIL_* settings."""

    address: str
    name: str
    reply_to: str = ""


class EmailError(Exception):
    """A provider refused or failed to send.

    Carries the provider, a short reason and the status, never the recipient,
    the body or credentials, so it is safe to log.
    """

    def __init__(self, provider: str, reason: str, status: int | None = None) -> None:
        super().__init__(f"{provider}: {reason}" + (f" (status {status})" if status is not None else ""))
        self.provider = provider
        self.reason = reason
        self.status = status


class EmailSender(Protocol):
    """What every provider adapter implements."""

    name: str

    def configured(self) -> bool:
        """True when the adapter's own settings are present."""

    def send(self, message: EmailMessage) -> str | None:
        """Send one email; return the provider's message ID when it gives one.

        Raises EmailError on any failure.
        """
