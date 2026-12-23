"""Backend protocol for spoken language identification."""

from __future__ import annotations

from typing import Protocol

from apps.runtime.services.lid.types import LidResult


class LidBackend(Protocol):
    """Identify the language of one PCM utterance."""

    async def identify(
        self,
        pcm: bytes,
        *,
        sample_rate: int,
        num_channels: int = 1,
    ) -> LidResult | None: ...

    async def aclose(self) -> None: ...
