"""Amazon SES adapter, on the SES v2 API through boto3.

Credentials come from the standard AWS chain (AWS_ACCESS_KEY_ID and
AWS_SECRET_ACCESS_KEY in the environment, or a role). boto3 is imported only
when SES is the selected provider.
"""

from __future__ import annotations

import logging
import threading
import time
from email.utils import formataddr
from typing import Any

from app.services.mail.base import EmailError, EmailMessage, SenderIdentity

logger = logging.getLogger(__name__)

_CONNECT_TIMEOUT_SECONDS = 5
_READ_TIMEOUT_SECONDS = 10
_clients: dict[str, Any] = {}
_clients_lock = threading.Lock()
_CREDENTIALS_RECHECK_SECONDS = 60
_credentials_found = False
_credentials_checked_at = float("-inf")


def _has_credentials() -> bool:
    """Whether boto3 finds AWS credentials (environment, shared files or a role).

    Only a success is remembered, because the role lookup can take a second and
    this runs on every ``is_configured()`` call. A failure, such as the instance
    metadata service being briefly unreachable at boot, is looked up again after
    a minute.
    """
    global _credentials_found, _credentials_checked_at
    if not _credentials_found and time.monotonic() - _credentials_checked_at >= _CREDENTIALS_RECHECK_SECONDS:
        _credentials_checked_at = time.monotonic()
        import boto3
        from botocore.exceptions import BotoCoreError

        try:
            _credentials_found = boto3.Session().get_credentials() is not None
        except BotoCoreError as exc:
            # Half-set or broken credentials (e.g. a key without its secret, or a
            # missing AWS_PROFILE) leave SES off instead of failing every caller.
            logger.error("SES is off: the AWS credentials can't be loaded (%s)", type(exc).__name__)
    return _credentials_found


def _client(region: str) -> Any:
    """One SES client per region, reused across sends (clients are thread-safe)."""
    with _clients_lock:
        client = _clients.get(region)
        if client is None:
            import boto3
            from botocore.config import Config

            client = boto3.client(
                "sesv2",
                region_name=region,
                config=Config(
                    connect_timeout=_CONNECT_TIMEOUT_SECONDS,
                    read_timeout=_READ_TIMEOUT_SECONDS,
                    retries={"total_max_attempts": 2, "mode": "standard"},
                ),
            )
            _clients[region] = client
        return client


class SesSender:
    """Sends through Amazon SES."""

    name = "ses"

    def __init__(self, settings: Any, identity: SenderIdentity) -> None:
        self._region = (settings.SES_REGION or "").strip()
        self._configuration_set = (settings.SES_CONFIGURATION_SET or "").strip()
        self._identity = identity

    def configured(self) -> bool:
        return bool(self._region) and _has_credentials()

    def send(self, message: EmailMessage) -> str | None:
        from botocore.exceptions import BotoCoreError, ClientError

        def utf8(value: str) -> dict[str, str]:
            return {"Data": value, "Charset": "UTF-8"}

        request: dict[str, Any] = {
            "FromEmailAddress": formataddr((self._identity.name, self._identity.address)),
            "Destination": {"ToAddresses": [message.to]},
            "Content": {
                "Simple": {
                    "Subject": utf8(message.subject),
                    "Body": {"Text": utf8(message.text), "Html": utf8(message.html)},
                }
            },
            "EmailTags": [{"Name": "type", "Value": message.tag}],
        }
        if self._identity.reply_to:
            request["ReplyToAddresses"] = [self._identity.reply_to]
        if self._configuration_set:
            request["ConfigurationSetName"] = self._configuration_set
        try:
            response = _client(self._region).send_email(**request)
        except ClientError as exc:
            error = exc.response.get("Error", {})
            status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            raise EmailError(self.name, str(error.get("Code") or "ClientError"), status) from exc
        except BotoCoreError as exc:  # credentials missing, timeouts, connection errors
            raise EmailError(self.name, type(exc).__name__) from exc
        return response.get("MessageId")
