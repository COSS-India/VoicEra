"""Bodhan Indic-Transcribe Realtime STT — OpenAI Realtime client on api.bodhan.ai.

Pipecat's ``OpenAIRealtimeSTTService`` already speaks the transcription
protocol Bodhan documents. This subclass only fixes what differs from OpenAI:

* Connect URL must include ``model=indic-transcribe-realtime`` as well as
  ``intent=transcription``. Pipecat builds ``{base_url}?intent=transcription``,
  so the websocket URL is overridden rather than putting a query on ``base_url``.
* ``turn_detection=False``: Silero ends the turn and the service commits on
  ``VADUserStoppedSpeakingFrame``. Bodhan has no server-side VAD.
* ``language`` is required and is the raw wire code (``hi``, ``or``, ``bhb``).
* ``lookahead_ms`` is injected into ``session.update`` transcription settings.
"""

from __future__ import annotations

from typing import Any

from loguru import logger
from pipecat.services.openai.stt import OpenAIRealtimeSTTService
from pipecat.services.settings import STTSettings

from apps.providers.runtime_language import language_code, translate_delta_language

from .catalog import (
    DEFAULT_LOOKAHEAD_MS,
    REALTIME_BASE_URL,
    STT_MODEL,
    realtime_connect_url,
    resolve_wire_language,
)

try:
    from websockets.protocol import State
except ModuleNotFoundError as exc:  # pragma: no cover - runtime extra
    raise ImportError(
        "websockets is required for BodhanSTTService. "
        'Install it with: pip install "pipecat-ai[openai]"'
    ) from exc


class BodhanSTTService(OpenAIRealtimeSTTService):
    """Stream audio to Bodhan Indic-Transcribe Realtime over ``/v1/realtime``."""

    def __init__(
        self,
        *,
        api_key: str,
        language: str = "hi",
        model: str = STT_MODEL,
        lookahead_ms: int = DEFAULT_LOOKAHEAD_MS,
        **kwargs,
    ):
        key = api_key.strip()
        if not key:
            raise ValueError("BodhanSTTService requires stt_api_key")

        wire = language.strip().lower()
        super().__init__(
            api_key=key,
            base_url=REALTIME_BASE_URL,
            turn_detection=False,
            settings=OpenAIRealtimeSTTService.Settings(model=model, language=wire),
            **kwargs,
        )
        self._wire_language = wire
        self._catalog_model = model
        self._lookahead_ms = lookahead_ms

        logger.info(
            "Bodhan STT initialized | model={} language={} lookahead_ms={}",
            model,
            wire,
            lookahead_ms,
        )

    async def _connect_websocket(self):
        """Connect with Bodhan's required ``model`` query parameter."""
        try:
            if self._websocket and self._websocket.state is State.OPEN:
                return

            self._session_ready = False
            model = str(self._settings.model or self._catalog_model)
            url = realtime_connect_url(model)
            self._websocket = await self._websocket_connect(
                uri=url,
                additional_headers={
                    "Authorization": f"Bearer {self._api_key}",
                },
            )
            await self._call_event_handler("on_connected")
        except Exception as exc:
            await self.push_error(
                error_msg=f"Error connecting to Bodhan Realtime STT: {exc}",
                exception=exc,
            )
            self._websocket = None

    async def _ws_send(self, message: dict):
        """Inject ``lookahead_ms`` into every transcription session.update."""
        if message.get("type") == "session.update":
            transcription = (
                message.get("session", {})
                .get("audio", {})
                .get("input", {})
                .get("transcription")
            )
            if isinstance(transcription, dict):
                transcription["lookahead_ms"] = self._lookahead_ms
        await super()._ws_send(message)

    async def _update_settings(self, delta: STTSettings) -> dict[str, Any]:
        """Apply a runtime settings change, such as a mid-call language switch."""
        translate_delta_language(
            delta, lambda lang: resolve_wire_language(self._catalog_model, lang)
        )
        changed = await super()._update_settings(delta)
        if "language" in changed:
            self._wire_language = language_code(self._settings.language)
            logger.info("Bodhan STT language switched to {}", self._wire_language)
        return changed
