"""ARQ worker configuration."""

from __future__ import annotations

from datetime import timezone as dt_timezone
from urllib.parse import urlparse

from arq import create_pool, cron
from arq.connections import ArqRedis, RedisSettings

from app.config import settings
from app.tasks.campaign_tasks import process_campaign_batch, sync_campaign_source
from app.tasks.eventlog_tasks import purge_events
from app.tasks.function_names import FunctionNames

parsed_url = urlparse(settings.REDIS_URL)
use_ssl = parsed_url.scheme == "rediss"

REDIS_SETTINGS = RedisSettings(
    host=parsed_url.hostname or "localhost",
    port=parsed_url.port or 6379,
    password=parsed_url.password,
    conn_timeout=10,
    ssl=use_ssl,
    ssl_check_hostname=False if use_ssl else None,
)


async def _on_worker_startup(ctx: dict) -> None:
    """Mask phone numbers in worker logs; register the mock provider if enabled."""
    from app.services.secure.startup import configure_secure_runtime

    configure_secure_runtime()


class WorkerSettings:
    functions = [sync_campaign_source, process_campaign_batch]
    # Daily at 21:30 UTC (03:00 IST).
    cron_jobs = [cron(purge_events, hour={21}, minute={30}, unique=True, timeout=3600)]
    timezone = dt_timezone.utc
    redis_settings = REDIS_SETTINGS
    max_jobs = 10
    on_startup = _on_worker_startup


_redis_pool: ArqRedis | None = None


async def get_arq_redis() -> ArqRedis:
    global _redis_pool
    if _redis_pool is None:
        _redis_pool = await create_pool(REDIS_SETTINGS)
    return _redis_pool


async def enqueue_job(function_name: FunctionNames, *args, **kwargs):
    redis = await get_arq_redis()
    return await redis.enqueue_job(function_name.value, *args, **kwargs)
