"""Shared Redis client (rate limiting, admission lock).

The client is cached per event loop: redis.asyncio connections bind to
the loop that opened them, so reusing a client after that loop closed
(tests, embedded runs) raises "attached to a different loop" and can
strand a held admission lock until its TTL. Recreate when the running
loop changes; the abandoned client belongs to a dead loop.
"""

from __future__ import annotations

import asyncio
from typing import Optional

import redis.asyncio as redis

from app.core.config import settings

_redis_client: Optional[redis.Redis] = None
_redis_loop: Optional[asyncio.AbstractEventLoop] = None


async def get_redis() -> redis.Redis:
    global _redis_client, _redis_loop
    loop = asyncio.get_running_loop()
    if _redis_client is None or _redis_loop is not loop:
        _redis_client = redis.from_url(
            settings.REDIS_URL,
            encoding="utf-8",
            decode_responses=True,
            socket_connect_timeout=0.35,
            socket_timeout=0.5,
        )
        _redis_loop = loop
    assert _redis_client is not None
    return _redis_client


async def close_redis() -> None:
    global _redis_client, _redis_loop
    if _redis_client is not None:
        await _redis_client.aclose()
        _redis_client = None
        _redis_loop = None
