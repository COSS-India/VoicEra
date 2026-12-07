"""Campaign status processor tests."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from app.services.campaign.status_processor import handle_call_terminal


@pytest.mark.asyncio
async def test_handle_call_terminal_releases_slot_without_campaign() -> None:
    with patch(
        "app.services.campaign.status_processor.campaign_call_dispatcher.release_call_slot",
        new_callable=AsyncMock,
    ) as release:
        await handle_call_terminal(
            call_id="call-1",
            campaign_id=None,
            queued_run_id=None,
            call_response="busy",
        )
        release.assert_awaited_once_with("call-1")


@pytest.mark.asyncio
async def test_handle_call_terminal_publishes_retry_on_busy() -> None:
    with (
        patch(
            "app.services.campaign.status_processor.campaign_call_dispatcher.release_call_slot",
            new_callable=AsyncMock,
        ),
        patch(
            "app.services.campaign.status_processor.circuit_breaker.record_and_evaluate",
            new_callable=AsyncMock,
        ) as breaker,
        patch(
            "app.services.campaign.status_processor.repo.get_campaign_by_id",
            return_value={
                "campaign_id": "camp-1",
                "retry_config": {
                    "enabled": True,
                    "retry_on_busy": True,
                    "retry_on_no_answer": True,
                    "retry_on_voicemail": False,
                },
            },
        ),
        patch(
            "app.services.campaign.status_processor.get_campaign_event_publisher",
            new_callable=AsyncMock,
        ) as publisher_factory,
    ):
        publisher = AsyncMock()
        publisher_factory.return_value = publisher
        await handle_call_terminal(
            call_id="call-1",
            campaign_id="camp-1",
            queued_run_id="qr-1",
            call_response="busy",
        )
        publisher.publish_retry_needed.assert_awaited_once()
        # A busy number is the person, not a fault: the breaker never sees it.
        breaker.assert_not_awaited()


def _patched(breaker_target: dict, campaign: dict | None = None):
    return (
        patch("app.services.campaign.status_processor.campaign_call_dispatcher.release_call_slot",
              new_callable=AsyncMock),
        patch("app.services.campaign.status_processor.circuit_breaker.record_and_evaluate",
              new_callable=AsyncMock),
        patch("app.services.campaign.status_processor.repo.get_campaign_by_id",
              return_value=campaign or {"campaign_id": "camp-1", "retry_config": {"enabled": True}}),
        patch("app.services.campaign.status_processor.get_campaign_event_publisher",
              new_callable=AsyncMock),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("response", ["busy", "no_answer", "voicemail", "cancelled"])
async def test_unanswered_numbers_never_reach_the_circuit_breaker(response: str) -> None:
    """Campaign 1 paused at 100% "failures" that were all busy or unanswered retries."""
    p_release, p_breaker, p_repo, p_pub = _patched({})
    with p_release, p_breaker as breaker, p_repo, p_pub as publisher_factory:
        publisher_factory.return_value = AsyncMock()
        await handle_call_terminal(call_id="c", campaign_id="camp-1", queued_run_id="qr", call_response=response)
        breaker.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_call_that_cannot_connect_is_a_breaker_failure_and_is_retried() -> None:
    p_release, p_breaker, p_repo, p_pub = _patched({})
    with p_release, p_breaker as breaker, p_repo, p_pub as publisher_factory:
        publisher = AsyncMock(); publisher_factory.return_value = publisher
        await handle_call_terminal(call_id="c", campaign_id="camp-1", queued_run_id="qr", call_response="failed")
        breaker.assert_awaited_once_with("camp-1", is_failure=True, call_id="c", reason="failed")
        publisher.publish_retry_needed.assert_awaited_once()


@pytest.mark.asyncio
async def test_an_answered_call_is_a_breaker_success_and_not_retried() -> None:
    p_release, p_breaker, p_repo, p_pub = _patched({})
    with p_release, p_breaker as breaker, p_repo, p_pub as publisher_factory:
        publisher = AsyncMock(); publisher_factory.return_value = publisher
        await handle_call_terminal(call_id="c", campaign_id="camp-1", queued_run_id="qr", call_response="answered")
        breaker.assert_awaited_once_with("camp-1", is_failure=False, call_id=None, reason=None)
        publisher.publish_retry_needed.assert_not_awaited()
