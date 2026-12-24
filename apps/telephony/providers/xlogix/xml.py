"""xlogix answer-stream XML.

``/answer`` builds the same ``/agent`` WebSocket URL for every provider. xlogix signs
its connections, so its calls go to ``/xlogix/stream``, which checks the signature.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit, urlunsplit
from xml.sax.saxutils import escape


def signed_stream_url(websocket_url: str) -> str:
    """Rewrite ``wss://host/agent/{org}/{agent}?call_id=..`` to the signed media route.

    The call id is dropped: the media route finds the call by the signed xlogix call id.
    """
    parts = urlsplit(websocket_url)
    prefix, found, agent = parts.path.rpartition("/agent/")
    if not found:
        raise ValueError(f"Not an agent WebSocket URL: {websocket_url!r}")
    return urlunsplit((parts.scheme, parts.netloc, f"{prefix}/xlogix/stream/{agent}", "", ""))


def build_answer_stream_xml(websocket_url: str, *, sample_rate: int = 16000, **_: Any) -> str:
    del sample_rate  # always 16 kHz PCM
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<Response>\n"
        '    <Stream bidirectional="true" contentType="audio/x-l16;rate=16000">'
        f"{escape(signed_stream_url(websocket_url))}</Stream>\n"
        "</Response>\n"
    )
