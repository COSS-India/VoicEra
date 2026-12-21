"""xlogix answer-stream XML placeholder.

xlogix opens the agent WebSocket directly and never calls ``/answer``.
This builder exists only so the registry surface matches other providers.
"""

from __future__ import annotations

from typing import Any


def build_answer_stream_xml(websocket_url: str, *, sample_rate: int = 16000, **_: Any) -> str:
    del websocket_url, sample_rate
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<Response>\n"
        "  <!-- xlogix does not use /answer Stream XML. -->\n"
        "</Response>\n"
    )
