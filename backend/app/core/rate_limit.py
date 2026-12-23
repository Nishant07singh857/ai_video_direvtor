"""Redis-backed sliding-window rate limiting with an honest fallback.

Before this module both limiters (global in ``app/main.py``, strict auth
in ``app/core/security_headers.py``) were process-local deques: with N
uvicorn workers the effective limit was N x the configured value.

Now the primary path is a single atomic Lua script in Redis (sorted set
per bucket: prune expired, count, add-if-under-limit), so every worker
shares one budget.  If Redis is unreachable the limiter degrades to the
previous in-process sliding window and backs off Redis retries for
``_REDIS_BACKOFF_SECONDS`` -- degraded, logged, and per-process only;
it never fails open to "no limit" and never blocks a request on a dead
Redis beyond the client's short socket timeouts (see ``app.core.redis``).
"""

from __future__ import annotations

import logging
import time
import uuid
from collections import defaultdict, deque
from typing import Any, Awaitable, Callable, Optional

logger = logging.getLogger(__name__)

_REDIS_BACKOFF_SECONDS = 30.0
_MAX_TRACKED_KEYS = 10_000

# Atomic check-and-record. Returns {allowed 0/1, retry_after_seconds}.
_SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local member = ARGV[4]
redis.call('ZREMRANGEBYSCORE', key, '-inf', now - window)
local count = redis.call('ZCARD', key)
if count >= limit then
  local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
  local retry = window
  if oldest[2] then retry = math.max(1, window - (now - tonumber(oldest[2]))) end
  return {0, retry}
end
redis.call('ZADD', key, now, member)
redis.call('PEXPIRE', key, math.ceil(window * 1000))
return {1, 0}
"""


async def _default_redis() -> Any:
    from app.core.redis import get_redis

    return await get_redis()


class SlidingWindowRateLimiter:
    """Shared (Redis) sliding-window limiter; in-process fallback.

    ``check`` records the hit when allowed and returns ``None``; when the
    bucket is full it records nothing and returns retry-after seconds.
    """

    def __init__(
        self,
        *,
        redis_factory: Optional[Callable[[], Awaitable[Any]]] = None,
        clock: Callable[[], float] = time.time,
        monotonic: Callable[[], float] = time.monotonic,
        key_prefix: str = "ratelimit",
    ) -> None:
        self._redis_factory = redis_factory or _default_redis
        self._clock = clock
        self._monotonic = monotonic
        self._key_prefix = key_prefix
        self._buckets: dict[str, deque[float]] = defaultdict(deque)
        self._redis_backoff_until = 0.0

    async def check(self, key: str, limit: int, window: float) -> Optional[float]:
        if self._monotonic() >= self._redis_backoff_until:
            try:
                return await self._check_redis(key, limit, window)
            except Exception as exc:  # Redis down: degrade, don't fail open
                self._redis_backoff_until = self._monotonic() + _REDIS_BACKOFF_SECONDS
                logger.warning(
                    "Redis rate limiter unavailable (%s); using per-process "
                    "fallback for %.0fs (effective limit scales with workers)",
                    exc,
                    _REDIS_BACKOFF_SECONDS,
                )
        return self._check_local(key, limit, window)

    async def _check_redis(self, key: str, limit: int, window: float) -> Optional[float]:
        client = await self._redis_factory()
        allowed, retry_after = await client.eval(
            _SLIDING_WINDOW_LUA,
            1,
            f"{self._key_prefix}:{key}",
            self._clock(),
            window,
            limit,
            uuid.uuid4().hex,
        )
        if int(allowed) == 1:
            return None
        return max(1.0, float(retry_after))

    def _check_local(self, key: str, limit: int, window: float) -> Optional[float]:
        now = self._monotonic()
        if len(self._buckets) >= _MAX_TRACKED_KEYS and key not in self._buckets:
            for stale in [
                k for k, b in self._buckets.items() if not b or now - b[-1] > window
            ]:
                del self._buckets[stale]
            while len(self._buckets) >= _MAX_TRACKED_KEYS:
                del self._buckets[next(iter(self._buckets))]
        bucket = self._buckets[key]
        while bucket and now - bucket[0] > window:
            bucket.popleft()
        if len(bucket) >= limit:
            return max(1.0, window - (now - bucket[0]))
        bucket.append(now)
        return None


# One shared limiter for the whole process (global + auth buckets are
# distinguished by key), so the fallback table/backoff are shared too.
shared_rate_limiter = SlidingWindowRateLimiter()
