"""xlogix account client: number routing and extensions of one organisation."""

from __future__ import annotations

from typing import Any, Dict, Optional

from apps.telephony.base import require_credentials

from . import application, recording
from .api import XlogixApi


class XlogixClient:
    """Client with the same method surface as the other telephony providers."""

    PROVIDER_LABEL = "xlogix"

    def __init__(self, auth_id: str, auth_token: str, base_url: str) -> None:
        creds = require_credentials(auth_id, auth_token, provider_label=self.PROVIDER_LABEL)
        if creds is None:
            raise ValueError(f"{self.PROVIDER_LABEL} Auth ID and Auth Token must be provided.")
        self.credentials = creds
        self._api = XlogixApi(base_url, creds.auth_id, creds.auth_token)
        self.base_url = self._api.base_url

    async def request(self, method: str, *path: str, json: Any = None) -> Any:
        """Call the partner API below ``/accounts/{auth_id}``."""
        return await self._api.request(
            method, "accounts", self.credentials.auth_id, *path, json=json
        )

    # --- Application / numbers ---

    async def create_application(self, app_name: str, answer_url: str) -> Dict[str, Any]:
        return await application.create_application(self, app_name, answer_url)

    async def delete_application(self, application_id: str) -> Dict[str, Any]:
        return await application.delete_application(self, application_id)

    async def update_application_name(
        self, application_id: str, app_name: str
    ) -> Dict[str, Any]:
        return await application.update_application_name(self, application_id, app_name)

    async def link_number(
        self,
        phone_number: str,
        application_id: str,
        *,
        stream_url: Optional[str] = None,
    ) -> Dict[str, Any]:
        return await application.link_number(
            self, phone_number, application_id, stream_url=stream_url
        )

    async def unlink_number(self, phone_number: str) -> Dict[str, Any]:
        return await application.unlink_number(self, phone_number)

    async def list_numbers(self) -> Dict[str, Any]:
        return await application.list_numbers(self)

    # --- Outbound call ---

    async def initiate_call(
        self,
        *,
        from_number: str,
        to_number: str,
        answer_url: str,
        answer_method: str = "POST",
        hangup_url: Optional[str] = None,
        hangup_method: str = "POST",
    ) -> Dict[str, Any]:
        del from_number, to_number, answer_url, answer_method, hangup_url, hangup_method
        return await application.initiate_call(self)

    # --- Extensions (raise XlogixApiError) ---

    async def list_extensions(self) -> list[dict[str, Any]]:
        return await self.request("GET", "extensions")

    async def add_extension(
        self, extension: str, name: str, email: str | None = None
    ) -> dict[str, Any]:
        """Add a phone. The answer holds ``sip_password``, which is not shown again."""
        body = {"extension": extension, "name": name, "email": email}
        return await self.request("POST", "extensions", json=body)

    async def rename_extension(self, extension: str, name: str) -> dict[str, Any]:
        return await self.request("PATCH", "extensions", extension, json={"name": name})

    async def delete_extension(self, extension: str) -> None:
        await self.request("DELETE", "extensions", extension)

    # --- Recording (Pipecat AudioBuffer only) ---

    async def start_call_recording(self, call_sid: str, time_limit_secs: int) -> Optional[str]:
        return await recording.start_call_recording(self, call_sid, time_limit_secs)

    async def fetch_recording_metadata(self, recording_id: str) -> Optional[dict]:
        return await recording.fetch_recording_metadata(self, recording_id)

    async def download_recording(self, recording_url: str) -> Optional[bytes]:
        return await recording.download_recording(self, recording_url)

    async def wait_and_download_recording(
        self,
        recording_id: str,
        max_attempts: int = recording.DEFAULT_POLL_ATTEMPTS,
        interval_secs: float = recording.DEFAULT_POLL_INTERVAL_SECS,
    ) -> Optional[bytes]:
        return await recording.wait_and_download_recording(
            self, recording_id, max_attempts=max_attempts, interval_secs=interval_secs
        )
