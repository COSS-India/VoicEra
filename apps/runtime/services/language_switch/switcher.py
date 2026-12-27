"""Language-aware service switchers for STT/TTS/LLM."""

from __future__ import annotations

import os
from types import SimpleNamespace
from typing import Any, Literal, cast

from loguru import logger
from pipecat.frames.frames import (
    LLMUpdateSettingsFrame,
    ManuallySwitchServiceFrame,
    STTUpdateSettingsFrame,
    TTSUpdateSettingsFrame,
)
from pipecat.pipeline.llm_switcher import LLMSwitcher
from pipecat.pipeline.service_switcher import (
    ServiceSwitcher,
    ServiceSwitcherStrategyManual,
)
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.services.llm_service import LLMService

from apps.runtime.services.language_switch.frames import LanguageSwitchFrame
from apps.runtime.services.language_switch.routes import LanguageRoute

ServiceKind = Literal["stt", "tts", "llm"]

# When every language of an agent maps to one service (one provider and model,
# e.g. Bodhan for all languages), Pipecat's ServiceSwitcher adds nothing but
# cost: it is a ParallelPipeline that sends every frame through filtered
# branches. ~8% of a runtime process's CPU at 300 calls. In that case the
# service goes into the pipeline itself, with the same language routing
# attached (attach_single_service_language). 0 = always use the switcher.
SINGLE_SERVICE_SWITCHING = os.getenv("RUNTIME_SINGLE_SERVICE_SWITCHING", "1").strip() != "0"


def _settings_update(kind: ServiceKind, route: LanguageRoute) -> Any:
    if kind == "stt":
        return STTUpdateSettingsFrame(service=route.service, delta=route.settings_delta)
    if kind == "tts":
        return TTSUpdateSettingsFrame(service=route.service, delta=route.settings_delta)
    return LLMUpdateSettingsFrame(service=route.service, delta=route.settings_delta)


def _sync_external_language(llm: Any, language: str) -> None:
    sync = getattr(llm, "sync_external_language", None)
    if callable(sync):
        sync(language)


class _LanguageRoutingMixin:
    """Shared language-route apply logic for STT/TTS/LLM switchers."""

    _kind: ServiceKind
    _routes: dict[str, LanguageRoute]
    _active_lang: str

    @property
    def active_language(self) -> str:
        return self._active_lang

    async def apply_language(self, language: str) -> bool:
        """Make ``language`` active. True if active afterwards; False if unknown/failed."""
        lang = (language or "").strip()
        if not lang or lang not in self._routes:
            return False
        if lang == self._active_lang:
            return True

        route = self._routes[lang]
        active = self.strategy.active_service  # type: ignore[attr-defined]
        if route.service is not active:
            switched = await self.strategy.handle_frame(  # type: ignore[attr-defined]
                ManuallySwitchServiceFrame(service=route.service),
                FrameDirection.DOWNSTREAM,
            )
            if switched is None:
                logger.warning(
                    "{} failed to switch to {} for language {}",
                    self.name,  # type: ignore[attr-defined]
                    route.service.name,
                    lang,
                )
                return False

        update = self._update_frame(route)
        await route.service.process_frame(update, FrameDirection.DOWNSTREAM)
        self._active_lang = lang
        await self._after_language_applied(lang)
        logger.info("{} active language -> {}", self.name, lang)  # type: ignore[attr-defined]
        return True

    async def _after_language_applied(self, language: str) -> None:
        """Hook for subclasses (e.g. LLM tool-handler sync)."""

    def _update_frame(self, route: LanguageRoute) -> Any:
        return _settings_update(self._kind, route)


class ModelServiceSwitcher(_LanguageRoutingMixin, ServiceSwitcher):
    """Switch or reconfigure pooled STT/TTS services on language change."""

    def __init__(
        self,
        *,
        kind: Literal["stt", "tts"],
        services: list[Any],
        routes: dict[str, LanguageRoute],
        primary_language: str,
    ) -> None:
        super().__init__(services, strategy_type=ServiceSwitcherStrategyManual)
        self._kind = kind
        self._routes = routes
        self._active_lang = primary_language

    async def process_frame(self, frame: Any, direction: FrameDirection) -> None:
        if isinstance(frame, LanguageSwitchFrame):
            await self.apply_language(frame.language)
            await self.push_frame(frame, direction)
            return
        await super().process_frame(frame, direction)


class ModelLLMSwitcher(_LanguageRoutingMixin, LLMSwitcher):
    """LLM switcher with language routes and tool-handler sync across members."""

    def __init__(
        self,
        *,
        services: list[Any],
        routes: dict[str, LanguageRoute],
        primary_language: str,
        context: LLMContext | None = None,
    ) -> None:
        super().__init__(
            llms=cast(list[LLMService], services),
            strategy_type=ServiceSwitcherStrategyManual,
        )
        self._kind = "llm"
        self._routes = routes
        self._active_lang = primary_language
        self._context = context

    def bind_context(self, context: LLMContext) -> None:
        """Attach the session LLMContext so tools stay synced after language switches."""
        self._context = context
        self._sync_registered_tool_handlers(context.tools)

    def pipeline_processors_after_output(self) -> list[FrameProcessor]:
        """Collect member LLMs' post-transport processors (e.g. deferred call ending)."""
        processors: list[FrameProcessor] = []
        for service in self.services:
            after_output = getattr(service, "pipeline_processors_after_output", None)
            if after_output is not None:
                processors.extend(after_output())
        return processors

    async def _after_language_applied(self, language: str) -> None:
        if self._context is not None:
            self._sync_registered_tool_handlers(self._context.tools)
        # Marker DLS LLMs keep a local language; LID/tool switches never reach
        # them as frames, so mirror the pipeline language onto every member.
        for llm in self.llms:
            _sync_external_language(llm, language)

    async def process_frame(self, frame: Any, direction: FrameDirection) -> None:
        if isinstance(frame, LanguageSwitchFrame):
            await self.apply_language(frame.language)
            await self.push_frame(frame, direction)
            return
        # LLMSwitcher.process_frame syncs tools on LLMContextFrame to all members.
        await super().process_frame(frame, direction)


class _SingleServiceLanguage:
    """Language routing for one service that sits in the pipeline by itself."""

    def __init__(
        self,
        service: Any,
        *,
        kind: ServiceKind,
        routes: dict[str, LanguageRoute],
        primary_language: str,
    ) -> None:
        self._service = service
        self._kind = kind
        self._routes = routes
        self._process_frame = service.process_frame  # the service's own
        service.active_language = primary_language

    async def apply_language(self, language: str) -> bool:
        """Make ``language`` active. True if active afterwards; False if unknown."""
        lang = (language or "").strip()
        if not lang or lang not in self._routes:
            return False
        if lang == self._service.active_language:
            return True
        update = _settings_update(self._kind, self._routes[lang])
        await self._process_frame(update, FrameDirection.DOWNSTREAM)
        self._service.active_language = lang
        if self._kind == "llm":
            _sync_external_language(self._service, lang)
        logger.info("{} active language -> {}", self._service.name, lang)
        return True

    async def process_frame(self, frame: Any, direction: FrameDirection) -> None:
        if isinstance(frame, LanguageSwitchFrame):
            await self.apply_language(frame.language)
            await self._service.push_frame(frame, direction)
            return
        await self._process_frame(frame, direction)


def attach_single_service_language(
    service: Any,
    *,
    kind: ServiceKind,
    routes: dict[str, LanguageRoute],
    primary_language: str,
) -> Any:
    """Give a lone service the switcher interface and return it for the pipeline.

    Behaves like a one-member ``ModelServiceSwitcher`` / ``ModelLLMSwitcher``:
    ``LanguageSwitchFrame`` applies the language's settings delta and moves on;
    ``apply_language``, ``active_language``, ``services`` and
    ``strategy.active_service`` work as they do on a switcher (LID gate, metrics,
    call wiring). There is just no ParallelPipeline around the service.
    """
    router = _SingleServiceLanguage(
        service, kind=kind, routes=routes, primary_language=primary_language
    )
    service.process_frame = router.process_frame
    service.apply_language = router.apply_language
    service.services = [service]
    service.strategy = SimpleNamespace(active_service=service)
    service.language_router = router
    return service
