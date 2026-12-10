"""Headers for the OpenAI-compatible Evon endpoint."""

import os

from openai import Omit, omit


def evon_headers(api_key: str) -> dict[str, str | Omit]:
    """Keep the host's OpenAI routing and custom headers out of Gnani requests."""
    headers: dict[str, str | Omit] = {"OpenAI-Organization": omit, "OpenAI-Project": omit}
    for line in os.environ.get("OPENAI_CUSTOM_HEADERS", "").splitlines():
        name, separator, _ = line.partition(":")
        if separator:
            headers[name.strip()] = omit
    return {**headers, "Authorization": f"Bearer {api_key}", "X-API-Key-ID": api_key}
