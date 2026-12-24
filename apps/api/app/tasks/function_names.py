"""ARQ function name constants."""

from __future__ import annotations

from enum import Enum


class FunctionNames(str, Enum):
    SYNC_CAMPAIGN_SOURCE = "sync_campaign_source"
    PROCESS_CAMPAIGN_BATCH = "process_campaign_batch"
    SUBMIT_OBD_CAMPAIGN = "submit_obd_campaign"
    REFRESH_OBD_CAMPAIGN_STATUS = "refresh_obd_campaign_status"
