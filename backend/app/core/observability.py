"""Dependency probes for health/readiness/metrics.

Honesty rules: a probe reports ``ok``/``status`` from an actual check with a
short timeout, ``disabled`` when the dependency is intentionally off (Celery
sync-fallback mode), and ``unavailable``/``not_configured`` when it cannot be
reached -- never a fabricated healthy.  Probe failures are returned as data,
never raised, and never include connection strings or exception text (which
can embed credentials) in the payload; the exception type is logged as an
alert-ready signal instead.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import time
from pathlib import Path
from typing import Any, Dict, Optional

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logger import StructuredLogger

logger = StructuredLogger("observability.probes")

DB_TIMEOUT_SECONDS = 2.0
REDIS_TIMEOUT_SECONDS = 0.5
CELERY_TIMEOUT_SECONDS = 1.0


def database_type_label(database_url: Optional[str] = None) -> Dict[str, str]:
    """Actual configured database kind + human label (never credentials).

    The landing page used to hardcode "PostgreSQL" even on a local
    SQLite dev setup; the label now comes from the real DATABASE_URL
    scheme so the UI cannot claim a database that is not in use.
    """
    url = (database_url if database_url is not None
           else str(getattr(settings, "DATABASE_URL", "") or "")).strip().lower()
    scheme = url.split("://", 1)[0].split("+", 1)[0] if "://" in url else ""
    if scheme == "sqlite":
        return {"database_type": "sqlite", "database_label": "SQLite (local)"}
    if scheme in ("postgresql", "postgres"):
        return {"database_type": "postgresql", "database_label": "PostgreSQL"}
    if scheme:
        return {"database_type": scheme, "database_label": scheme}
    return {"database_type": "unknown", "database_label": "Database"}


async def check_database(db: AsyncSession) -> Dict[str, Any]:
    """Ping the DB through an existing session."""
    t0 = time.monotonic()
    label = database_type_label()
    try:
        await asyncio.wait_for(db.execute(text("SELECT 1")), timeout=DB_TIMEOUT_SECONDS)
        return {"ok": True, "status": "connected",
                "latency_ms": round((time.monotonic() - t0) * 1000, 1), **label}
    except Exception as exc:
        logger.alert("dependency_down", "database probe failed",
                     dependency="database", error_type=type(exc).__name__)
        return {"ok": False, "status": "unavailable", "latency_ms": None, **label}


async def check_database_standalone() -> Dict[str, Any]:
    """Ping the DB with a fresh session (root /health has no request session)."""
    from app.core.database import async_session_maker

    try:
        async with async_session_maker() as session:
            return await check_database(session)
    except Exception as exc:  # session factory itself failed
        logger.alert("dependency_down", "database session creation failed",
                     dependency="database", error_type=type(exc).__name__)
        return {"ok": False, "status": "unavailable", "latency_ms": None,
                **database_type_label()}


def check_disk() -> Dict[str, Any]:
    """Free space on the media volume (informational; readiness gates on writability)."""
    try:
        disk = shutil.disk_usage(settings.MEDIA_STORAGE_ROOT)
        free_gb = round(disk.free / (1024 ** 3), 2)
        return {"ok": free_gb > 0.5, "free_gb": free_gb,
                "total_gb": round(disk.total / (1024 ** 3), 2)}
    except Exception as exc:
        logger.alert("dependency_down", "disk probe failed",
                     dependency="disk", error_type=type(exc).__name__)
        return {"ok": False, "free_gb": None, "total_gb": None}


def check_storage_writable() -> bool:
    try:
        root = Path(settings.MEDIA_STORAGE_ROOT).resolve()
        root.mkdir(parents=True, exist_ok=True)
        probe = root / ".readiness_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except Exception as exc:
        logger.alert("dependency_down", "storage writability probe failed",
                     dependency="storage", error_type=type(exc).__name__)
        return False


def check_ffmpeg() -> Dict[str, Any]:
    """FFmpeg presence honouring the configured path before PATH lookup."""
    configured = settings.FFMPEG_PATH
    path = configured if configured else shutil.which("ffmpeg")
    ok = bool(path and os.path.isfile(path) and os.access(path, os.X_OK))
    if not ok:
        # Warning (not alert) per probe: health polls would spam alerts; the
        # readiness payload + job_queue/ffmpeg status are the alert surface.
        logger.warning("ffmpeg binary not found/executable", event="ffmpeg_missing",
                       dependency="ffmpeg", configured=bool(configured))
    # Do not leak the absolute filesystem path in public health payloads.
    return {"ok": ok, "status": "available" if ok else "missing"}


def _redis_requirement() -> Dict[str, Any]:
    """Redis is required only when Celery workers are expected.

    With Celery disabled the app runs on the sync fallback, so a missing
    Redis is an optional/degraded extra -- the landing page must say so
    instead of showing a red "Unhealthy" for a by-design local setup.
    """
    required = bool(getattr(settings, "CELERY_ENABLED", False))
    return {"required": required, "optional": not required}


def _redis_down(status: str) -> Dict[str, Any]:
    req = _redis_requirement()
    if req["optional"]:
        return {"ok": False, "status": f"{status}_optional", **req,
                "detail": "Redis optional hai (Celery off, sync fallback); "
                          "app bina Redis chal raha hai"}
    return {"ok": False, "status": status, **req,
            "detail": "Celery on hai; Redis broker chahiye"}


async def check_redis() -> Dict[str, Any]:
    redis_url = getattr(settings, "REDIS_URL", None)
    if not redis_url:
        return _redis_down("not_configured")
    client = None
    try:
        import redis.asyncio as aioredis

        client = aioredis.from_url(
            redis_url,
            socket_connect_timeout=0.35,
            socket_timeout=REDIS_TIMEOUT_SECONDS,
        )
        await asyncio.wait_for(client.ping(), timeout=REDIS_TIMEOUT_SECONDS + 0.5)
        return {"ok": True, "status": "connected", **_redis_requirement(),
                "detail": "Redis connected"}
    except Exception as exc:
        # Optional Redis being down is expected locally; alerting on every
        # health poll would cry wolf.  Required Redis down still alerts.
        if _redis_requirement()["required"]:
            logger.alert("dependency_down", "redis probe failed",
                         dependency="redis", error_type=type(exc).__name__)
        return _redis_down("unavailable")
    finally:
        if client is not None:
            try:
                await client.aclose()
            except Exception:
                pass


def _celery_ping() -> bool:
    from app.workers import celery_app

    replies = celery_app.control.inspect(timeout=CELERY_TIMEOUT_SECONDS).ping()
    return bool(replies)


async def check_celery() -> Dict[str, Any]:
    """Celery worker liveness; ``disabled`` (not unhealthy) in sync-fallback mode."""
    if not settings.CELERY_ENABLED:
        return {"ok": True, "status": "disabled",
                "detail": "sync fallback; no worker expected"}
    try:
        alive = await asyncio.wait_for(
            asyncio.to_thread(_celery_ping), timeout=CELERY_TIMEOUT_SECONDS + 1.0)
    except Exception as exc:
        logger.alert("dependency_down", "celery probe failed",
                     dependency="celery", error_type=type(exc).__name__)
        return {"ok": False, "status": "unavailable"}
    if not alive:
        logger.alert("dependency_down", "no celery worker replied to ping",
                     dependency="celery")
    return {"ok": alive, "status": "connected" if alive else "no_workers"}


async def job_queue_depth(db: Optional[AsyncSession] = None) -> Optional[Dict[str, int]]:
    """Queued/running render-job counts from the DB; ``None`` when unreadable.

    Returning ``None`` (exported as ``job_queue_depth_available 0``) instead of
    zeros keeps a DB outage from masquerading as an empty queue.
    """
    from app.models import RenderJob, RenderJobStatus

    async def _count(session: AsyncSession) -> Dict[str, int]:
        depth: Dict[str, int] = {}
        for status in (RenderJobStatus.QUEUED, RenderJobStatus.RUNNING):
            result = await asyncio.wait_for(
                session.execute(
                    select(func.count(RenderJob.id)).where(RenderJob.status == status)),
                timeout=DB_TIMEOUT_SECONDS,
            )
            depth[status.value] = int(result.scalar() or 0)
        return depth

    try:
        if db is not None:
            return await _count(db)
        from app.core.database import async_session_maker

        async with async_session_maker() as session:
            return await _count(session)
    except Exception as exc:
        logger.alert("dependency_down", "job queue depth probe failed",
                     dependency="database", error_type=type(exc).__name__)
        return None
