"""Sending email through one provider-neutral interface.

``EMAIL_PROVIDER`` picks the adapter (``ses``, ``mailtrap``, or ``none`` to turn
email off). Callers build an ``EmailMessage`` with ``app.services.mail.templates``
and call ``send()``. Nothing outside this package names a provider.

Adding a provider: a module implementing ``EmailSender`` (see ``base.py``), one
entry in ``PROVIDERS``, its own prefixed settings, and the shared adapter tests.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from app.config import settings
from app.services.mail.base import EmailError, EmailMessage, EmailSender, SenderIdentity
from app.services.mail.mailtrap import MailtrapSender
from app.services.mail.ses import SesSender

logger = logging.getLogger(__name__)

PROVIDERS: dict[str, Callable[[Any, SenderIdentity], EmailSender]] = {
    "mailtrap": MailtrapSender,
    "ses": SesSender,
}

__all__ = ["PROVIDERS", "EmailError", "EmailMessage", "check_configuration", "is_configured", "send"]


def _provider_name() -> str:
    return (settings.EMAIL_PROVIDER or "").strip().lower()


def _sender() -> EmailSender | None:
    factory = PROVIDERS.get(_provider_name())
    if factory is None:
        return None
    identity = SenderIdentity(
        address=(settings.EMAIL_FROM_ADDRESS or "").strip(),
        name=(settings.EMAIL_FROM_NAME or "").strip(),
        reply_to=(settings.EMAIL_REPLY_TO or "").strip(),
    )
    return factory(settings, identity)


def is_configured() -> bool:
    """True when the selected provider has its settings and a sender is set."""
    sender = _sender()
    return bool(sender and sender.configured() and (settings.EMAIL_FROM_ADDRESS or "").strip())


def send(message: EmailMessage) -> bool:
    """Send one email. Returns False on any failure, which is logged without the
    recipient, the body or any link."""
    sender = _sender()
    if sender is None or not is_configured():
        logger.warning("Email not sent (%s): email isn't configured", message.tag)
        return False
    try:
        message_id = sender.send(message)
    except EmailError as exc:
        logger.error("Email not sent (%s) via %s: %s status=%s", message.tag, exc.provider, exc.reason, exc.status)
        return False
    except Exception as exc:  # noqa: BLE001 - an adapter bug must not break the caller's request
        logger.error("Email not sent (%s) via %s: %s", message.tag, sender.name, type(exc).__name__)
        return False
    logger.info("Email sent (%s) via %s id=%s", message.tag, sender.name, message_id or "-")
    return True


def check_configuration() -> None:
    """Log at startup when email is switched on but can't send."""
    if settings.EMAIL_VERIFICATION_REQUIRED and not is_configured():
        logger.error("EMAIL_VERIFICATION_REQUIRED is on but email isn't set up, so nobody can sign up")
    name = _provider_name()
    if name in ("", "none"):
        logger.info("Email is off (EMAIL_PROVIDER=%s)", name or "unset")
        return
    if name not in PROVIDERS:
        logger.error("EMAIL_PROVIDER=%s isn't a known provider (%s); email is off", name, ", ".join(sorted(PROVIDERS)))
        return
    if not is_configured():
        logger.warning(
            "EMAIL_PROVIDER=%s is missing its settings (SES: SES_REGION and AWS credentials; "
            "Mailtrap: MAILTRAP_API_TOKEN) or EMAIL_FROM_ADDRESS; email is off",
            name,
        )
