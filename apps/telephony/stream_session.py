"""WebSocket media stream helpers (provider-agnostic)."""

from __future__ import annotations

import json
from typing import Any

from loguru import logger

from apps.telephony.providers.go2market.stream_protocol import normalize_start_message

_PREAMBLE_EVENTS = frozenset({"connected"})
_EARLY_EVENTS = frozenset({"media"})


async def recv_media_stream_start(websocket: Any, *, max_messages: int = 200) -> dict[str, Any]:
    """Read JSON WebSocket messages until ``event == start``.

    Ignores preamble events such as ``connected`` (Go To Market / Twilio-style)
    and ``media`` frames sent before ``start`` (Vobiz).
    Returns the full parsed ``start`` message dict.

    Raises:
        ValueError: On invalid JSON, unexpected end, or missing start.
    """
    early_media = 0
    for _ in range(max_messages):
        raw = await websocket.receive_text()
        try:
            data: dict[str, Any] = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid WebSocket JSON: {exc}") from exc

        event = str(data.get("event") or "").strip().lower()
        if event in _EARLY_EVENTS:
            early_media += 1
            if early_media == 1:
                logger.warning("Media stream: got {!r} before start; dropping until start", event)
            continue
        # Diagnostic: dump carrier handshake so we can confirm which fields
        # (from/to/direction/streamSid/…) arrive on real inbound legs.
        logger.info(
            "Media stream inbound event={!r} top_keys={} payload={}",
            event,
            sorted(data.keys()),
            json.dumps(data, default=str, ensure_ascii=False),
        )
        if event in _PREAMBLE_EVENTS:
            continue
        if event == "start":
            if early_media:
                logger.info("Media stream: dropped {} media frame(s) before start", early_media)
            return normalize_start_message(data)
        raise ValueError(f"Expected start event, got {event!r}")

    raise ValueError(
        f"Expected start event before WebSocket message limit ({early_media} media frames, no start)"
    )
