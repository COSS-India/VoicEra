"""A campaign whose lines are all busy waits; it does not fail."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services.campaign.errors import ConcurrentSlotAcquisitionError
from app.tasks import campaign_tasks


@pytest.fixture
def batch(monkeypatch: pytest.MonkeyPatch):
    publisher, repo = AsyncMock(), MagicMock()
    dispatcher = MagicMock(process_batch=AsyncMock())
    monkeypatch.setattr(campaign_tasks, "repo", repo)
    monkeypatch.setattr(campaign_tasks, "campaign_call_dispatcher", dispatcher)
    monkeypatch.setattr(
        campaign_tasks, "get_campaign_event_publisher", AsyncMock(return_value=publisher)
    )
    return publisher, repo, dispatcher


def test_busy_lines_schedule_the_next_batch(batch):
    publisher, repo, dispatcher = batch
    dispatcher.process_batch.side_effect = ConcurrentSlotAcquisitionError("busy")
    asyncio.run(campaign_tasks.process_campaign_batch({}, "c1", 10))
    publisher.publish_batch_completed.assert_awaited_once()
    publisher.publish_batch_failed.assert_not_awaited()
    repo.update_campaign.assert_not_called()


def test_other_errors_still_fail_the_campaign(batch):
    publisher, repo, dispatcher = batch
    dispatcher.process_batch.side_effect = RuntimeError("boom")
    with pytest.raises(RuntimeError):
        asyncio.run(campaign_tasks.process_campaign_batch({}, "c1", 10))
    publisher.publish_batch_failed.assert_awaited_once()
    repo.update_campaign.assert_called_once_with("c1", state="failed")
