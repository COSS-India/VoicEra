"""External-call metadata log (X-R17): service, data type, sizes, timing, status."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from loguru import logger


@dataclass
class ExtCall:
    bytes_in: int = 0
    status: str | None = None


@asynccontextmanager
async def external_call(
    store: Any, run_id: str | None, service: str, data_type: str, bytes_out: int
) -> AsyncIterator[ExtCall]:
    started_at, t0, call = datetime.now(timezone.utc), time.monotonic(), ExtCall()
    try:
        yield call
    except BaseException as exc:
        if call.status is None:
            call.status = type(exc).__name__
        raise
    finally:
        status = call.status if call.status is not None else "unknown"
        ms = int((time.monotonic() - t0) * 1000)
        # ponytail: sync pymongo call inside the event loop; fine for ~50 calls, move to a thread or batch if it shows in timing.
        try:
            store.log_external_call(
                run_id=run_id,
                service=service,
                data_type=data_type,
                bytes_out=bytes_out,
                bytes_in=call.bytes_in,
                started_at=started_at,
                ms=ms,
                status=status,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"external call log not saved: {type(exc).__name__}")
