"""One service for every language: no ServiceSwitcher, same language switching."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pipecat.frames.frames import LLMUpdateSettingsFrame, STTUpdateSettingsFrame
from pipecat.processors.frame_processor import FrameDirection

from apps.runtime.services.language_switch import switcher as sw
from apps.runtime.services.language_switch.frames import LanguageSwitchFrame
from apps.runtime.services.language_switch.routes import LanguageRoute

DOWN = FrameDirection.DOWNSTREAM


class _Service:
    """Stands in for a Pipecat service: records what it processes and pushes."""

    def __init__(self, name: str = "svc") -> None:
        self.name = name
        self.processed: list = []
        self.pushed: list = []
        self.synced: list[str] = []

    async def process_frame(self, frame, direction) -> None:
        self.processed.append(frame)

    async def push_frame(self, frame, direction) -> None:
        self.pushed.append(frame)

    def sync_external_language(self, language: str) -> None:
        self.synced.append(language)


def _attach(kind: str = "stt") -> _Service:
    service = _Service()
    routes = {
        lang: LanguageRoute(
            service=service, settings_delta=MagicMock(name=f"delta-{lang}")
        )
        for lang in ("hi", "mr")
    }
    return sw.attach_single_service_language(
        service, kind=kind, routes=routes, primary_language="hi"
    )


@pytest.mark.asyncio
async def test_switch_frame_applies_the_settings_delta_and_moves_on():
    svc = _attach()
    assert svc.active_language == "hi"
    frame = LanguageSwitchFrame(language="mr")
    await svc.process_frame(frame, DOWN)
    updates = [f for f in svc.processed if isinstance(f, STTUpdateSettingsFrame)]
    assert len(updates) == 1 and updates[0].service is svc
    assert updates[0].delta._extract_mock_name() == "delta-mr"
    assert svc.active_language == "mr"
    assert svc.pushed == [frame]  # passes on to the next switcher in the pipeline


@pytest.mark.asyncio
async def test_unknown_or_current_language_changes_nothing():
    svc = _attach()
    assert await svc.apply_language("kn") is False
    assert await svc.apply_language("hi") is True
    assert svc.processed == [] and svc.active_language == "hi"


@pytest.mark.asyncio
async def test_other_frames_reach_the_service_untouched():
    svc = _attach()
    other = MagicMock(name="audio-frame")
    await svc.process_frame(other, DOWN)
    assert svc.processed == [other] and svc.pushed == []


@pytest.mark.asyncio
async def test_switcher_interface_is_there_for_lid_and_metrics():
    svc = _attach()
    assert svc.services == [svc]
    assert svc.strategy.active_service is svc
    assert await svc.apply_language("mr") is True  # LID gate calls this directly


@pytest.mark.asyncio
async def test_llm_mirrors_the_language_onto_marker_llms():
    svc = _attach("llm")
    await svc.process_frame(LanguageSwitchFrame(language="mr"), DOWN)
    assert isinstance(svc.processed[0], LLMUpdateSettingsFrame)
    assert svc.synced == ["mr"]


AGENT = {
    "org_id": "o1",
    "config": {
        "language": {"primary": "hi", "secondary": ["mr"]},
        "models": {
            lang: {
                "stt_config": {
                    "provider": "bodhan",
                    "model": "indic-transcribe-realtime",
                    "language": lang,
                },
                "tts_config": {
                    "provider": "bodhan",
                    "model": "IndicSpeak-v2",
                    "language": lang,
                },
                "llm_config": {"provider": "gemma4", "model": "gemma-4-26b-a4b"},
            }
            for lang in ("hi", "mr")
        },
    },
}


async def _build(single: bool):
    from apps.runtime.services.language_switch import pool

    with (
        patch.object(sw, "SINGLE_SERVICE_SWITCHING", single),
        patch.object(
            pool, "merge_stack_with_auth", new=AsyncMock(side_effect=lambda s, **_: s)
        ),
        patch.object(
            pool,
            "_create_service",
            # Pipecat's switchers link real processors; a MagicMock satisfies them.
            side_effect=lambda kind, stack: (
                _Service(kind) if single else MagicMock(name=kind)
            ),
        ),
        patch.object(
            pool, "build_settings_delta", side_effect=lambda *a, **k: MagicMock()
        ),
    ):
        return await pool.build_language_switchers(AGENT)


@pytest.mark.asyncio
async def test_one_service_per_kind_goes_into_the_pipeline_bare():
    stt, tts, llm = await _build(single=True)
    for svc in (stt, tts, llm):
        assert isinstance(svc, _Service) and svc.services == [svc]
        assert svc.active_language == "hi"


@pytest.mark.asyncio
async def test_switch_off_keeps_pipecat_switchers():
    stt, tts, llm = await _build(single=False)
    assert isinstance(stt, sw.ModelServiceSwitcher)
    assert isinstance(tts, sw.ModelServiceSwitcher)
    assert isinstance(llm, sw.ModelLLMSwitcher)
