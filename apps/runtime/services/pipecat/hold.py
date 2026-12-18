"""One-shot hold/filler messages while waiting for LLM responses."""

from __future__ import annotations

import asyncio
import random
from collections.abc import Callable
from typing import Any

from loguru import logger
from pipecat.frames.frames import TextFrame, TTSSpeakFrame


def _clean_messages(raw: list[Any] | None) -> list[str]:
    return [str(m).strip() for m in (raw or []) if str(m).strip()]


def parse_hold_messages(
    raw: Any,
) -> tuple[dict[str, list[str]], list[str]]:
    """Normalize API ``hold_messages`` to ``(by_lang, fallback)``.

    Legacy list → fallback for every language. Dict → per-language lists;
    empty-string key is the shared default.
    """
    if isinstance(raw, dict):
        by_lang = {
            str(lang): _clean_messages(msgs if isinstance(msgs, list) else None)
            for lang, msgs in raw.items()
        }
        fallback = by_lang.pop("", [])
        return by_lang, fallback
    if isinstance(raw, list):
        return {}, _clean_messages(raw)
    return {}, []


def messages_for_language(
    by_lang: dict[str, list[str]],
    fallback: list[str],
    language: str | None,
) -> list[str]:
    lang = (language or "").strip()
    if lang and by_lang.get(lang):
        return by_lang[lang]
    if fallback:
        return fallback
    if lang:
        return []
    return next((msgs for msgs in by_lang.values() if msgs), [])


class HoldMessageHandler:
    """Play a single hold message if the LLM has not responded within a timeout."""

    def __init__(
        self,
        *,
        messages_by_lang: dict[str, list[str]],
        fallback_messages: list[str],
        timeout_seconds: float,
        tts: Any,
        active_language: Callable[[], str] | None = None,
    ) -> None:
        self._messages_by_lang = messages_by_lang
        self._fallback_messages = fallback_messages
        self._timeout_seconds = timeout_seconds
        self._tts = tts
        self._active_language = active_language
        self._task: asyncio.Task[None] | None = None
        self._cancelled = False

    def _messages(self) -> list[str]:
        lang = ""
        if self._active_language is not None:
            lang = str(self._active_language() or "").strip()
        elif hasattr(self._tts, "active_language"):
            lang = str(getattr(self._tts, "active_language", "") or "").strip()
        return messages_for_language(
            self._messages_by_lang, self._fallback_messages, lang
        )

    async def on_inference_started(self) -> None:
        await self.cancel()
        self._cancelled = False
        self._task = asyncio.create_task(self._wait_and_play())

    async def cancel(self) -> None:
        self._cancelled = True
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _wait_and_play(self) -> None:
        try:
            await asyncio.sleep(self._timeout_seconds)
        except asyncio.CancelledError:
            return
        messages = self._messages()
        if self._cancelled or not messages:
            return
        message = random.choice(messages)
        logger.info("Playing hold message after {:.2f}s wait", self._timeout_seconds)
        await self._tts.queue_frame(
            TTSSpeakFrame(message, append_to_context=False),
        )


def hold_from_behaviour(
    behaviour: dict[str, Any],
    tts: Any,
) -> HoldMessageHandler | None:
    by_lang, fallback = parse_hold_messages(behaviour.get("hold_messages"))
    timeout_raw = behaviour.get("hold_message_timeout_seconds")
    if timeout_raw is None:
        return None
    timeout_seconds = float(timeout_raw)
    if timeout_seconds <= 0:
        return None
    if not by_lang and not fallback:
        return None
    if not any(by_lang.values()) and not fallback:
        return None

    return HoldMessageHandler(
        messages_by_lang=by_lang,
        fallback_messages=fallback,
        timeout_seconds=timeout_seconds,
        tts=tts,
    )


def register_hold_handlers(
    user_aggregator: Any,
    llm: Any,
    hold_handler: HoldMessageHandler | None,
    *,
    idle_handler: Any | None = None,
) -> None:
    if idle_handler is not None or hold_handler is not None:

        @user_aggregator.event_handler("on_user_turn_started")
        async def on_user_turn_started(aggregator: Any, strategy: Any) -> None:
            if idle_handler is not None:
                idle_handler.reset()
            if hold_handler is not None:
                await hold_handler.cancel()

    if hold_handler is None:
        return

    @user_aggregator.event_handler("on_user_turn_inference_triggered")
    async def on_user_turn_inference_triggered(
        aggregator: Any, strategy: Any
    ) -> None:
        await hold_handler.on_inference_started()

    llm_processors = getattr(llm, "services", None) or [llm]

    def _register_llm_cancel(processor: Any) -> None:
        @processor.event_handler("on_after_push_frame")
        async def on_llm_after_push_frame(_processor: Any, frame: Any) -> None:
            if isinstance(frame, TextFrame):
                await hold_handler.cancel()

    for llm_processor in llm_processors:
        _register_llm_cancel(llm_processor)
