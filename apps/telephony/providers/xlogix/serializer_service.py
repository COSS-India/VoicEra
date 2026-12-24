"""xlogix frame serializer registration (requires pipecat).

Imported only by ``load_frame_serializers()`` — not loaded by the API.
"""

from __future__ import annotations

from typing import Any

from apps.telephony.providers.xlogix.serializers import XlogixFrameSerializer
from apps.telephony.registry import register_frame_serializer


@register_frame_serializer("xlogix")
def create_frame_serializer(**_: Any) -> XlogixFrameSerializer:
    # One socket carries one call, so messages need no stream or call id.
    return XlogixFrameSerializer()
