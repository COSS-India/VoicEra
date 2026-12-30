"""xlogix media WebSocket serializer: binary PCM16 in, ``playAudio`` JSON out."""

from __future__ import annotations

import base64
import json

from loguru import logger
from pipecat.frames.frames import (
    AudioRawFrame,
    EndFrame,
    Frame,
    InputAudioRawFrame,
    InterruptionFrame,
)
from pipecat.serializers.base_serializer import FrameSerializer

from .rates import WIRE_SAMPLE_RATE


class XlogixFrameSerializer(FrameSerializer):
    """Serializer for one xlogix call. The ``start`` message is read before the pipeline runs."""

    async def serialize(self, frame: Frame) -> str | bytes | None:
        if isinstance(frame, InterruptionFrame):
            return json.dumps({"type": "killAudio"})
        if isinstance(frame, AudioRawFrame):
            # One message per frame, never None: pipecat 1.8.1 leaves a frame that was
            # not written out of the recording buffer. xlogix joins the short clips.
            return json.dumps(
                {
                    "type": "playAudio",
                    "data": {
                        "audioContentType": "raw",
                        "sampleRate": frame.sample_rate,
                        "audioContent": base64.b64encode(frame.audio).decode("ascii"),
                    },
                }
            )
        return None

    async def deserialize(self, data: str | bytes) -> Frame | None:
        if isinstance(data, bytes):
            if not data:
                return None
            return InputAudioRawFrame(audio=data, sample_rate=WIRE_SAMPLE_RATE, num_channels=1)
        try:
            message = json.loads(data)
        except ValueError:
            return None
        kind = message.get("type") if isinstance(message, dict) else None
        if kind == "stop":
            logger.info("xlogix stop received (reason={})", message.get("reason"))
            return EndFrame()
        if kind == "error":
            logger.warning(
                "xlogix refused a message: {} {}", message.get("code"), message.get("message")
            )
        return None
