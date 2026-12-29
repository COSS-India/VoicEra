"""HTTP LID backend (model-server gateway or compatible service)."""

from __future__ import annotations

import io
import wave

import httpx
from loguru import logger

from apps.runtime.services.lid.types import LidResult


class HttpLidBackend:
    """POST PCM as WAV to ``{base_url}{path}`` (default ``/audio/lid``)."""

    def __init__(
        self,
        *,
        base_url: str,
        path: str = "/audio/lid",
        timeout_seconds: float = 5.0,
    ) -> None:
        self._path = path if path.startswith("/") else f"/{path}"
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            timeout=httpx.Timeout(timeout_seconds),
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    @staticmethod
    def pcm16_to_wav_bytes(pcm: bytes, *, sample_rate: int, num_channels: int = 1) -> bytes:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(max(1, num_channels))
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(pcm)
        return buf.getvalue()

    async def identify(
        self,
        pcm: bytes,
        *,
        sample_rate: int,
        num_channels: int = 1,
    ) -> LidResult | None:
        if not pcm:
            return None
        wav = self.pcm16_to_wav_bytes(
            pcm,
            sample_rate=sample_rate,
            num_channels=num_channels,
        )
        try:
            response = await self._client.post(
                self._path,
                files={"audio": ("utterance.wav", wav, "audio/wav")},
            )
        except httpx.HTTPError as exc:
            logger.warning("LID request failed: {}", exc)
            return None

        if response.status_code >= 400:
            logger.warning(
                "LID HTTP {}: {}",
                response.status_code,
                (response.text or "")[:200],
            )
            return None

        try:
            data = response.json()
        except ValueError:
            logger.warning("LID returned non-JSON body")
            return None

        language = str(data.get("language") or "").strip().lower()
        if not language:
            return None
        try:
            score = float(data.get("score") or 0.0)
        except (TypeError, ValueError):
            score = 0.0
        try:
            duration = float(data.get("duration_seconds") or 0.0)
        except (TypeError, ValueError):
            duration = 0.0
        try:
            inference_ms = float(data.get("inference_time_ms") or 0.0)
        except (TypeError, ValueError):
            inference_ms = 0.0

        return LidResult(
            language=language,
            score=score,
            duration_seconds=duration,
            inference_time_ms=inference_ms,
        )
