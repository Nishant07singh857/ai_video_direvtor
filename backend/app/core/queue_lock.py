"""Atomic render-queue admission: serialize cap-check + job creation.

The queue caps in ``app.api.rendering`` used to be count-then-create
with no lock, so concurrent requests could all observe "under cap" and
all create jobs (a close bound, not an exact one).

``render_queue_lock`` closes that race: callers hold it across
``_enforce_render_queue_caps`` *and* the job-row creation/commit, so
the next admission check only runs after the previous job is counted.

Primary path is a Redis lock (``SET NX PX`` + token-checked release),
which serializes across processes/workers.  If Redis is unreachable it
degrades to an in-process ``asyncio.Lock`` -- exact within one process,
not across workers -- and logs that degradation.  The lock TTL bounds
the damage of a holder dying mid-admission (admission is a count query
plus one insert; 30s is generous).
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Awaitable, Callable, Optional

logger = logging.getLogger(__name__)

_LOCK_KEY = "lock:render-queue-admission"
_RELEASE_LUA = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
  return redis.call('DEL', KEYS[1])
end
return 0
"""

_local_lock: Optional[asyncio.Lock] = None
_local_lock_loop: Optional[asyncio.AbstractEventLoop] = None


def _get_local_lock() -> asyncio.Lock:
    global _local_lock, _local_lock_loop
    loop = asyncio.get_running_loop()
    if _local_lock is None or _local_lock_loop is not loop:
        _local_lock = asyncio.Lock()
        _local_lock_loop = loop
    return _local_lock


async def _default_redis() -> Any:
    from app.core.redis import get_redis

    return await get_redis()


class QueueAdmissionTimeout(TimeoutError):
    """Admission lock not acquired in time; caller should 503 + retry."""


@asynccontextmanager
async def render_queue_lock(
    *,
    redis_factory: Optional[Callable[[], Awaitable[Any]]] = None,
    acquire_timeout: float = 10.0,
    ttl_seconds: float = 30.0,
    poll_interval: float = 0.05,
) -> AsyncIterator[None]:
    factory = redis_factory or _default_redis
    token = uuid.uuid4().hex
    client: Any = None
    try:
        client = await factory()
        deadline = time.monotonic() + acquire_timeout
        while True:
            acquired = await client.set(
                _LOCK_KEY, token, nx=True, px=int(ttl_seconds * 1000)
            )
            if acquired:
                break
            if time.monotonic() >= deadline:
                raise QueueAdmissionTimeout(
                    "render queue admission lock busy; retry shortly"
                )
            await asyncio.sleep(poll_interval)
    except QueueAdmissionTimeout:
        raise
    except Exception as exc:
        # Redis unreachable: exact admission within this process only.
        logger.warning(
            "Redis admission lock unavailable (%s); using in-process lock "
            "(queue caps are exact per-process, not across workers)",
            exc,
        )
        async with _get_local_lock():
            yield
        return
    try:
        yield
    finally:
        try:
            await client.eval(_RELEASE_LUA, 1, _LOCK_KEY, token)
        except Exception:
            logger.warning(
                "Could not release render admission lock; it expires via TTL"
            )
